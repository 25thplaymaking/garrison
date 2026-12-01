"""Startup phases in the server health monitor.

A container being up used to flip a server from "starting" to "running" on the
first poll, so the panel read "Online" while the game was still downloading
mods. The monitor now reads the current run's log for the boot phase and only
promotes the server once the game is online.
"""
from datetime import datetime, timedelta, timezone

import os

import pytest

from services import server_health_monitor as mon

NOW = datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)
RUN = "2026-11-30T19:55:00Z"

STEAMCMD = "Update state (0x61) downloading, progress: 12.34 (1590000000 / 12884901888)"
MOD_DL = "BACKEND      : Addon Download started 5965550F24A0C152 - ACE Core"
ADDONS_READY = "BACKEND      : Required addons are ready to use."
GAME_CREATED = "ENGINE       : Game successfully created."
ONLINE = "DEFAULT      : Entered online game state."
# As the game writes them to the profile console.log (seen on a live server).
CONSOLE_DOWNLOAD = "\n".join([
    "01:41:27.456 BACKEND      : Download",
    "01:41:27.456  BACKEND      : Downloading 1 addons:",
    "01:41:27.456  BACKEND      : Fort Stewart: [=======>___________] 32% 1236/3779 MB",
    "01:41:27.456  BACKEND      : Download speed 9483.06 KB/s",
])


class _Coll:
    def __init__(self):
        self.updates = []

    async def update_one(self, query, update):
        self.updates.append((query, update))

    async def insert_one(self, doc):
        pass

    async def find_one(self, query, projection=None, sort=None):
        return None


class _DB:
    def __init__(self):
        self.managed_servers = _Coll()
        self.server_incidents = _Coll()


@pytest.fixture
def env(monkeypatch):
    db = _DB()
    state = {"logs": "", "console": "", "a2s": False, "since": "unset", "a2s_calls": 0}

    async def fake_logs(name, tail=200, since=None):
        state["since"] = since
        return state["logs"]

    def fake_console(server, since):
        return state["console"]

    async def fake_a2s(host, port, timeout_seconds=3.0):
        state["a2s_calls"] += 1
        return {"name": "x"} if state["a2s"] else None

    async def fake_notify(server):
        pass

    monkeypatch.setattr(mon, "db", db)
    monkeypatch.setattr(mon.docker_agent, "get_container_logs", fake_logs)
    monkeypatch.setattr(mon, "_read_run_console_log", fake_console)
    monkeypatch.setattr(mon, "query_a2s_info", fake_a2s)
    monkeypatch.setattr(mon, "sync_server_notifications", fake_notify)
    return db, state


def _server(**extra):
    return {"id": "s1", "name": "Ops", "status": "starting",
            "startup_grace_until": NOW + timedelta(minutes=5), **extra}


async def _evaluate(server, status_info):
    await mon._evaluate_server(server, "s1", "Ops", "reforger-s1",
                               server["status"], status_info, now=NOW)


def _running(started_at=RUN):
    return {"running": True, "status": "running", "started_at": started_at, "restart_count": 0}


def _last_set(db):
    return db.managed_servers.updates[-1][1]["$set"]


@pytest.mark.parametrize("lines,phase", [
    ([], None),
    ([STEAMCMD], "updating_game"),
    ([STEAMCMD, MOD_DL], "downloading_mods"),
    ([CONSOLE_DOWNLOAD], "downloading_mods"),
    ([MOD_DL, ADDONS_READY], "initializing"),
    ([ADDONS_READY, GAME_CREATED], "initializing"),
    # Seen live: the game loaded mission configs, then fetched a missing addon.
    ([ADDONS_READY, CONSOLE_DOWNLOAD], "downloading_mods"),
])
def test_scan_reports_the_latest_phase(lines, phase):
    assert mon.scan_startup_phase("\n".join(lines)) == (phase, False)


def test_scan_reports_online():
    assert mon.scan_startup_phase("\n".join([MOD_DL, ADDONS_READY, ONLINE]))[1] is True


@pytest.mark.asyncio
async def test_running_container_downloading_mods_stays_starting(env):
    db, state = env
    state["logs"] = "\n".join([STEAMCMD, MOD_DL])

    await _evaluate(_server(), _running())

    updates = _last_set(db)
    assert "status" not in updates
    assert updates["startup_phase"] == "downloading_mods"
    assert updates["startup_phase_run"] == RUN
    # Only this run's log is read: an earlier boot's "online" must not count.
    assert state["since"] == int(datetime(2026, 11, 30, 19, 55, tzinfo=timezone.utc).timestamp())
    # No Steam query while mods are still downloading.
    assert state["a2s_calls"] == 0


@pytest.mark.asyncio
async def test_online_line_promotes_to_running(env):
    db, state = env
    state["logs"] = "\n".join([MOD_DL, ADDONS_READY, GAME_CREATED, ONLINE])

    await _evaluate(_server(startup_phase="initializing", startup_phase_run=RUN), _running())

    updates = _last_set(db)
    assert updates["status"] == "running"
    assert updates["readiness_state"] == "ready"
    assert updates["startup_phase"] is None


@pytest.mark.asyncio
async def test_phase_is_kept_when_markers_scroll_out(env):
    db, state = env
    state["logs"] = "SCRIPT       : compiling..."

    await _evaluate(_server(startup_phase="initializing", startup_phase_run=RUN), _running())

    # Nothing changed, so nothing is written.
    assert db.managed_servers.updates == []


@pytest.mark.asyncio
async def test_new_run_starts_over(env):
    db, state = env
    state["logs"] = ""

    await _evaluate(
        _server(startup_phase="initializing", startup_phase_run="2026-11-30T18:00:00Z"),
        _running(),
    )

    updates = _last_set(db)
    assert updates["startup_phase"] == "starting"
    assert updates["startup_phase_run"] == RUN


@pytest.mark.asyncio
async def test_steam_query_confirms_ready_while_initializing(env):
    db, state = env
    state["logs"] = ADDONS_READY
    state["a2s"] = True

    await _evaluate(_server(), _running())

    assert _last_set(db)["status"] == "running"


@pytest.mark.asyncio
async def test_untracked_run_is_promoted_after_the_fallback_window(env):
    db, state = env
    started = (NOW - timedelta(seconds=mon.STARTUP_UNTRACKED_PROMOTE_SECONDS + 1)).isoformat()

    await _evaluate(_server(), _running(started))

    assert _last_set(db)["status"] == "running"


@pytest.mark.asyncio
async def test_death_before_progress_is_a_startup_failure(env, monkeypatch):
    db, _ = env
    calls = []

    async def fake_failure(server, server_id, server_name):
        calls.append("startup_failure")

    async def fake_crash(*args):
        calls.append("crash")

    monkeypatch.setattr(mon, "_handle_startup_failure", fake_failure)
    monkeypatch.setattr(mon, "_handle_crash", fake_crash)
    dead = {"running": False, "status": "exited", "started_at": RUN, "restart_count": 0}

    await _evaluate(_server(startup_grace_until=NOW - timedelta(seconds=1)), dead)

    assert calls == ["startup_failure"]


@pytest.mark.asyncio
async def test_death_mid_boot_is_handled_as_a_crash(env, monkeypatch):
    _, state = env
    state["logs"] = "ENGINE (F): something broke"
    calls = []

    async def fake_failure(server, server_id, server_name):
        calls.append("startup_failure")

    async def fake_crash(*args):
        calls.append("crash")

    monkeypatch.setattr(mon, "_handle_startup_failure", fake_failure)
    monkeypatch.setattr(mon, "_handle_crash", fake_crash)
    dead = {"running": False, "status": "exited", "started_at": RUN, "restart_count": 0}

    await _evaluate(
        _server(startup_grace_until=NOW - timedelta(seconds=1),
                startup_phase="downloading_mods", startup_phase_run=RUN),
        dead,
    )

    assert calls == ["crash"]


def test_workspace_summary_carries_the_startup_phase():
    # The workspace header polls /summary, not the full server document.
    from routes.servers import _server_summary_response

    summary = _server_summary_response(
        {"id": "s1", "name": "Ops", "status": "starting", "startup_phase": "downloading_mods"},
    )
    assert summary["startup_phase"] == "downloading_mods"


@pytest.mark.asyncio
async def test_console_log_download_after_init_line_shows_downloading(env):
    db, state = env
    state["logs"] = STEAMCMD
    state["console"] = "\n".join([ADDONS_READY, CONSOLE_DOWNLOAD])

    await _evaluate(_server(startup_phase="initializing", startup_phase_run=RUN), _running())

    assert _last_set(db)["startup_phase"] == "downloading_mods"


def _write(path, text, mtime):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (mtime, mtime))


def test_console_reader_reads_this_runs_log_in_order(tmp_path):
    run_start = 1_800_000_000
    _write(tmp_path / "logs" / "logs_old" / "console.log", ONLINE, run_start - 600)
    _write(tmp_path / "logs" / "logs_new" / "console.log", f"{ADDONS_READY}\n{MOD_DL}", run_start + 30)

    text = mon._read_run_console_log({"profile_path": str(tmp_path)}, run_start)

    assert text.splitlines() == [ADDONS_READY, MOD_DL]


def test_console_reader_ignores_a_log_older_than_the_run(tmp_path):
    run_start = 1_800_000_000
    # The new run has not opened its log yet; the previous boot's must not count.
    _write(tmp_path / "logs" / "logs_old" / "console.log", ONLINE, run_start - 600)

    assert mon._read_run_console_log({"profile_path": str(tmp_path)}, run_start) == ""


@pytest.mark.asyncio
async def test_old_container_during_restart_does_not_promote(env):
    db, state = env
    # The route marked the server starting; the old run is still shutting down
    # and its log says online.
    state["logs"] = ONLINE
    state["a2s"] = True
    requested = NOW - timedelta(seconds=10)

    await _evaluate(_server(last_started=requested), _running())

    assert db.managed_servers.updates == []


@pytest.mark.asyncio
async def test_new_container_after_restart_still_promotes(env):
    db, state = env
    state["logs"] = ONLINE
    requested = NOW - timedelta(seconds=60)
    started = (requested + timedelta(seconds=15)).isoformat()

    await _evaluate(_server(last_started=requested), _running(started))

    assert _last_set(db)["status"] == "running"


@pytest.mark.asyncio
async def test_restart_guard_gives_up_after_the_handover_window(env):
    db, state = env
    # Docker's clock runs behind the panel's: never hold the server forever.
    state["logs"] = ONLINE
    requested = NOW - timedelta(seconds=mon.RESTART_HANDOVER_SECONDS + 1)
    started = (requested - timedelta(seconds=5)).isoformat()

    await _evaluate(_server(last_started=requested), _running(started))

    assert _last_set(db)["status"] == "running"


@pytest.mark.asyncio
async def test_death_mid_boot_with_mongo_datetimes_is_a_crash(env, monkeypatch):
    _, state = env
    state["logs"] = "ENGINE (F): something broke"
    calls = []

    async def fake_failure(server, server_id, server_name):
        calls.append("startup_failure")

    async def fake_crash(*args):
        calls.append("crash")

    monkeypatch.setattr(mon, "_handle_startup_failure", fake_failure)
    monkeypatch.setattr(mon, "_handle_crash", fake_crash)
    dead = {"running": False, "status": "exited", "started_at": RUN, "restart_count": 0}
    # Mongo returns datetimes without a timezone.
    grace = (NOW - timedelta(seconds=1)).replace(tzinfo=None)

    await _evaluate(
        _server(startup_grace_until=grace, startup_phase="downloading_mods", startup_phase_run=RUN),
        dead,
    )

    assert calls == ["crash"]


def test_mongo_datetimes_are_read_as_utc():
    naive = datetime(2026, 11, 30, 20, 0)
    assert mon._parse_datetime(naive) == NOW
