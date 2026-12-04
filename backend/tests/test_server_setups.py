"""Server setups (issues #1, #3): capture, inheritance, apply."""
import asyncio
import copy

import pytest

import routes.server_setups as routes
from services import server_setups as setups
from tests.memory_db import MemoryDb

USER = {"id": "u1", "username": "admin"}


def make_server(server_id="s1", *, scenario="{A}Conflict", name="Ops Night", mods=None, admins=None, fps=60):
    return {
        "id": server_id,
        "name": f"panel-{server_id}",
        "config": {
            "bindAddress": "0.0.0.0",
            "bindPort": 2001,
            "publicPort": 2001,
            "a2s": {"address": "0.0.0.0", "port": 17777},
            "rcon": {"address": "127.0.0.1", "port": 19999, "password": "rcon-secret"},
            "game": {
                "name": name,
                "password": "join-secret",
                "passwordAdmin": "admin-secret",
                "scenarioId": scenario,
                "maxPlayers": 64,
                "admins": admins if admins is not None else ["111"],
                "mods": [{"modId": "AAA", "name": "Mod A"}],
                "gameProperties": {"serverMaxViewDistance": 2500, "disableThirdPerson": "DISABLE"},
            },
        },
        # Stored shape: modId, and the Server Admin Tools entry without its flag.
        "mods": mods if mods is not None else [
            {"modId": "AAA", "name": "Mod A"},
            {"modId": "5AAAC70D754245DD", "name": "Server Admin Tools"},
        ],
        "startup_parameters": ["-maxFPS 60"],
        "max_fps": fps,
        "sat_enabled": True,
    }


# ── Pure inheritance logic ────────────────────────────────────────────────────

def test_capture_keeps_the_setup_and_leaves_ports_and_secrets():
    values = setups.capture(make_server())
    assert values["config.game.scenarioId"] == "{A}Conflict"
    assert values["config.game.name"] == "Ops Night"
    assert values["config.game.admins"] == ["111"]
    assert values["config.game.gameProperties.serverMaxViewDistance"] == 2500
    assert values["max_fps"] == 60
    assert [m["modId"] for m in values["mods"]] == ["AAA"]  # required mods are re-added on apply
    for path in values:
        assert not path.startswith(("config.a2s", "config.rcon", "config.bindPort", "config.publicPort", "config.bindAddress"))
    assert "config.game.password" not in values
    assert "config.game.passwordAdmin" not in values
    assert "config.game.mods" not in values


def test_child_stores_only_what_it_changes_and_follows_the_parent():
    base = {"id": "base", "parent_id": "", "overrides": setups.diff(setups.capture(make_server()), {})}
    test_server = make_server(scenario="{B}Training", mods=[{"modId": "BBB", "name": "Mod B"}])
    child = {"id": "child", "parent_id": "base", "overrides": setups.diff(setups.capture(test_server), setups.resolve(base, {"base": base}))}
    assert sorted(o["path"] for o in child["overrides"]) == ["config.game.scenarioId", "mods"]

    # Change the default: the child picks it up, its own scenario stays.
    base["overrides"] = setups.diff(setups.capture(make_server(admins=["111", "222"], fps=90)), {})
    resolved = setups.resolve(child, {"base": base, "child": child})
    assert resolved["config.game.admins"] == ["111", "222"]
    assert resolved["max_fps"] == 90
    assert resolved["config.game.scenarioId"] == "{B}Training"
    assert [m["modId"] for m in resolved["mods"]] == ["BBB"]


def test_a_value_the_child_dropped_stays_dropped():
    parent = make_server()
    child_server = copy.deepcopy(parent)
    del child_server["config"]["game"]["gameProperties"]["serverMaxViewDistance"]
    base = {"id": "base", "overrides": setups.diff(setups.capture(parent), {})}
    child = {"id": "c", "parent_id": "base", "overrides": setups.diff(setups.capture(child_server), setups.resolve(base, {}))}
    assert child["overrides"] == [{"path": "config.game.gameProperties.serverMaxViewDistance", "removed": True}]
    assert "config.game.gameProperties.serverMaxViewDistance" not in setups.resolve(child, {"base": base})


def test_loops_and_missing_parents_are_reported():
    a = {"id": "a", "parent_id": "b", "overrides": []}
    b = {"id": "b", "parent_id": "a", "overrides": []}
    with pytest.raises(setups.SetupChainError):
        setups.resolve(a, {"a": a, "b": b})
    with pytest.raises(setups.SetupChainError):
        setups.resolve({"id": "x", "parent_id": "gone"}, {})
    assert setups.would_loop("a", "b", {"a": a, "b": {"id": "b", "parent_id": "a"}})
    assert not setups.would_loop("a", "b", {"b": {"id": "b", "parent_id": ""}})


def test_server_update_keeps_the_target_servers_ports_and_passwords():
    values = setups.capture(make_server(scenario="{B}Training", name="Training"))
    target = make_server("s2")
    target["config"]["bindPort"] = 2011
    target["config"]["rcon"]["port"] = 20009
    target["config"]["game"]["password"] = "other-join"
    target["config"]["game"]["gameProperties"]["fastValidation"] = True  # not in the setup: dropped
    update = setups.server_update(values, target)
    config = update["config"]
    assert config["bindPort"] == 2011
    assert config["rcon"] == target["config"]["rcon"]
    assert config["game"]["password"] == "other-join"
    assert config["game"]["passwordAdmin"] == "admin-secret"
    assert config["game"]["scenarioId"] == "{B}Training"
    assert config["game"]["name"] == "Training"
    assert "fastValidation" not in config["game"]["gameProperties"]
    # The mod list rides in the config: the server update reads it from there.
    assert [m["modId"] for m in config["game"]["mods"]] == ["AAA"]
    assert "mods" not in update
    assert update["max_fps"] == 60


# ── Routes ────────────────────────────────────────────────────────────────────

@pytest.fixture
def store(monkeypatch):
    db = MemoryDb(
        server_setups=[],
        managed_servers=[
            make_server("ops"),
            make_server("train", scenario="{B}Training", mods=[{"modId": "BBB", "name": "Mod B"}]),
        ],
    )
    monkeypatch.setattr(routes, "db", db)

    async def no_audit(*a, **k):
        return {}

    monkeypatch.setattr(routes, "log_audit", no_audit)
    return db


def run(coro):
    return asyncio.run(coro)


def by_name(result, name):
    return next(s for s in result["setups"] if s["name"] == name)


def test_first_setup_is_the_default_and_the_next_inherits_from_it(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    result = run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER))
    default, training = by_name(result, "Default"), by_name(result, "Training")
    assert default["is_default"] and not training["is_default"]
    assert training["parent_name"] == "Default"
    assert sorted(o["label"] for o in training["overrides"]) == ["Mod list", "Scenario"]
    assert training["summary"]["scenario_id"] == "{B}Training"
    assert training["summary"]["server_name"] == "Ops Night"  # inherited
    assert default["children"] == ["Training"]


def test_updating_the_default_from_a_server_flows_into_children(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER))
    store.managed_servers.rows[0]["max_fps"] = 144
    default_id = by_name(run(routes.list_setups(USER)), "Default")["id"]
    result = run(routes.capture_setup(default_id, routes.SetupFromServer(server_id="ops"), USER))
    assert by_name(result, "Training")["summary"]["max_fps"] == 144


def test_reset_makes_a_value_follow_the_parent_again(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    training = by_name(run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER)), "Training")
    result = run(routes.reset_setup_value(training["id"], routes.SetupReset(path="config.game.scenarioId"), USER))
    assert by_name(result, "Training")["summary"]["scenario_id"] == "{A}Conflict"
    with pytest.raises(Exception) as info:
        run(routes.reset_setup_value(training["id"], routes.SetupReset(path="config.game.scenarioId"), USER))
    assert getattr(info.value, "status_code", None) == 404


def test_deleting_a_parent_keeps_every_child_value(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    before = by_name(run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER)), "Training")
    default_id = by_name(run(routes.list_setups(USER)), "Default")["id"]
    after = by_name(run(routes.delete_setup(default_id, USER)), "Training")
    assert after["parent_id"] == ""
    assert after["summary"] == before["summary"]
    assert after["value_count"] == before["value_count"]


def test_reparenting_keeps_values_and_refuses_loops(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    training = by_name(run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER)), "Training")
    standalone = by_name(run(routes.update_setup(training["id"], routes.SetupUpdate(parent_id=""), USER)), "Training")
    assert standalone["summary"] == training["summary"]
    default_id = by_name(run(routes.list_setups(USER)), "Default")["id"]
    run(routes.update_setup(default_id, routes.SetupUpdate(parent_id=training["id"]), USER))
    with pytest.raises(Exception) as info:
        run(routes.update_setup(training["id"], routes.SetupUpdate(parent_id=default_id), USER))
    assert getattr(info.value, "status_code", None) == 409


def test_names_are_unique_and_duplicate_copies_the_changes(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    training = by_name(run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER)), "Training")
    with pytest.raises(Exception) as info:
        run(routes.create_setup(routes.SetupCreate(name="training", server_id="train"), USER))
    assert getattr(info.value, "status_code", None) == 409
    copy_row = by_name(run(routes.duplicate_setup(training["id"], routes.SetupDuplicate(name="Training 2"), USER)), "Training 2")
    assert copy_row["summary"] == training["summary"] and copy_row["parent_name"] == "Default"


def test_make_default_moves_the_flag(store):
    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    training = by_name(run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER)), "Training")
    result = run(routes.make_default_setup(training["id"], USER))
    assert [s["name"] for s in result["setups"] if s["is_default"]] == ["Training"]


def test_apply_goes_through_the_normal_config_save(store, monkeypatch):
    import routes.servers as server_routes

    run(routes.create_setup(routes.SetupCreate(name="Default", server_id="ops"), USER))
    training = by_name(run(routes.create_setup(routes.SetupCreate(name="Training", server_id="train"), USER)), "Training")
    seen = {}

    async def fake_update(server_id, body, current_user):
        seen["id"], seen["body"] = server_id, body
        return {"needs_reconfigure": False}

    monkeypatch.setattr(server_routes, "update_server", fake_update)
    result = run(routes.apply_setup(training["id"], routes.SetupApply(server_id="ops"), USER))
    assert seen["id"] == "ops"
    assert seen["body"].config["game"]["scenarioId"] == "{B}Training"
    assert seen["body"].config["game"]["password"] == "join-secret"  # the server's own
    assert [m["modId"] for m in seen["body"].config["game"]["mods"]] == ["BBB"]
    assert result["setup"]["name"] == "Training"
    ops = next(s for s in store.managed_servers.rows if s["id"] == "ops")
    assert ops["setup"]["id"] == training["id"]
    assert by_name(run(routes.list_setups(USER)), "Training")["servers"] == ["panel-ops"]
