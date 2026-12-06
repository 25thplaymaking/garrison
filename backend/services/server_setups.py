"""Server setups: a server's whole loadout saved under a name, with inheritance.

A setup holds what makes a server "this event" or "the training server": the
mod list, scenario, server name, admins, game settings and runtime options. It
does not hold what belongs to one machine (ports, addresses, RCON) or secrets
(join, admin and RCON passwords); those stay on each server.

Inheritance (issue #1): a setup with a parent stores only the values it
changes. Everything else comes from the parent, so editing the parent (usually
the default setup) carries into every child that did not override that value.

Values are kept flat, one entry per leaf path ("config.game.scenarioId",
"mods", "max_fps"); lists are leaves. Overrides are stored as a list of
{"path", "value"} (or {"path", "removed": True}) so no dotted key ever becomes
a Mongo field name.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Iterable, List, Optional

# Server fields (outside `config`) that a setup carries.
RUNTIME_FIELDS = (
    "mods",
    "startup_parameters",
    "max_fps",
    "log_stats_enabled",
    "sat_enabled",
    "script_limit_patch",
    "auto_restart",
    "max_restart_attempts",
)

# Config paths that belong to one server or are secrets. Never captured, and
# kept from the target server when a setup is applied.
SERVER_OWNED_CONFIG_PATHS = (
    "bindAddress",
    "bindPort",
    "publicAddress",
    "publicPort",
    "a2s",
    "rcon",
    "game.password",
    "game.passwordAdmin",
    # The mod list travels as the top-level "mods" field instead.
    "game.mods",
)

MAX_PARENT_DEPTH = 10


def _is_server_owned(config_path: str) -> bool:
    return any(config_path == owned or config_path.startswith(owned + ".") for owned in SERVER_OWNED_CONFIG_PATHS)


def _flatten(value: Any, prefix: str, out: Dict[str, Any]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            _flatten(child, f"{prefix}.{key}" if prefix else str(key), out)
    else:
        out[prefix] = copy.deepcopy(value)


def _mod_id(mod: Dict[str, Any]) -> str:
    return str(mod.get("modId") or mod.get("mod_id") or mod.get("id") or "").strip().upper()


def _portable_mods(mods: Iterable[Any]) -> List[Dict[str, Any]]:
    # Server Admin Tools is re-added from sat_enabled on apply. The stored entry
    # does not always keep its system_managed flag, so match its id too.
    from config import SERVER_SAT_REQUIRED_MOD_ID

    sat_id = SERVER_SAT_REQUIRED_MOD_ID.upper()
    return [
        copy.deepcopy(m) for m in mods or []
        if isinstance(m, dict) and not m.get("system_managed") and _mod_id(m) != sat_id
    ]


def capture(server: Dict[str, Any]) -> Dict[str, Any]:
    """The portable values of a server, as a flat {path: value} map."""
    flat: Dict[str, Any] = {}
    config_flat: Dict[str, Any] = {}
    _flatten(server.get("config") or {}, "", config_flat)
    for path, value in config_flat.items():
        if path and not _is_server_owned(path):
            flat[f"config.{path}"] = value
    for field in RUNTIME_FIELDS:
        if field not in server:
            continue
        flat[field] = _portable_mods(server[field]) if field == "mods" else copy.deepcopy(server[field])
    return flat


def diff(values: Dict[str, Any], base: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Overrides that turn `base` into `values`."""
    overrides: List[Dict[str, Any]] = []
    for path in sorted(set(values) | set(base)):
        if path not in values:
            overrides.append({"path": path, "removed": True})
        elif path not in base or base[path] != values[path]:
            overrides.append({"path": path, "value": copy.deepcopy(values[path])})
    return overrides


def apply_overrides(base: Dict[str, Any], overrides: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for entry in overrides or []:
        path = entry.get("path")
        if not path:
            continue
        if entry.get("removed"):
            result.pop(path, None)
        else:
            result[path] = copy.deepcopy(entry.get("value"))
    return result


class SetupChainError(ValueError):
    """A parent is missing or the parents loop back on themselves."""


def chain(setup: Dict[str, Any], by_id: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The setup and its parents, root first."""
    lineage = [setup]
    seen = {setup.get("id")}
    current = setup
    while current.get("parent_id"):
        parent = by_id.get(current["parent_id"])
        if parent is None:
            raise SetupChainError(f"Setup {current.get('name')!r} inherits from a setup that no longer exists.")
        if parent.get("id") in seen or len(lineage) > MAX_PARENT_DEPTH:
            raise SetupChainError("Setups inherit from each other in a loop.")
        seen.add(parent.get("id"))
        lineage.append(parent)
        current = parent
    return list(reversed(lineage))


def resolve(setup: Dict[str, Any], by_id: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Every value a setup ends up with, its own and inherited."""
    values: Dict[str, Any] = {}
    for link in chain(setup, by_id):
        values = apply_overrides(values, link.get("overrides") or [])
    return values


def resolve_parent(setup: Dict[str, Any], by_id: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    parent = by_id.get(setup.get("parent_id") or "")
    return resolve(parent, by_id) if parent else {}


def would_loop(setup_id: str, parent_id: Optional[str], by_id: Dict[str, Dict[str, Any]]) -> bool:
    """True when making `parent_id` the parent of `setup_id` creates a loop."""
    current = parent_id
    for _ in range(MAX_PARENT_DEPTH + 1):
        if not current:
            return False
        if current == setup_id:
            return True
        current = (by_id.get(current) or {}).get("parent_id")
    return True


def _set_path(root: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cursor = root
    for part in parts[:-1]:
        if not isinstance(cursor.get(part), dict):
            cursor[part] = {}
        cursor = cursor[part]
    cursor[parts[-1]] = copy.deepcopy(value)


def _get_path(root: Dict[str, Any], path: str) -> Any:
    cursor: Any = root
    for part in path.split("."):
        if not isinstance(cursor, dict) or part not in cursor:
            return None
        cursor = cursor[part]
    return cursor


def setup_config(values: Dict[str, Any]) -> Dict[str, Any]:
    """The nested config part of a flat value map (no server-owned paths)."""
    config: Dict[str, Any] = {}
    for path, value in values.items():
        if path.startswith("config."):
            _set_path(config, path[len("config."):], value)
    return config


def server_update(values: Dict[str, Any], server: Dict[str, Any]) -> Dict[str, Any]:
    """Fields to write to `server` so it runs the setup.

    The config is rebuilt from the setup, then the server's own ports,
    addresses, RCON and passwords are put back: applying a setup never moves a
    server to other ports or changes who can log in.
    """
    config = setup_config(values)
    stored = server.get("config") or {}
    for owned in SERVER_OWNED_CONFIG_PATHS:
        if owned == "game.mods":
            continue
        current = _get_path(stored, owned)
        if current is not None:
            _set_path(config, owned, current)
    if "mods" in values:
        # In the config, not as the `mods` field: the server update takes the
        # mod list from config.game.mods whenever a config is sent, and the
        # config normaliser fills that key from the server's current mods.
        config.setdefault("game", {})["mods"] = copy.deepcopy(values["mods"])
    update: Dict[str, Any] = {"config": config}
    for field in RUNTIME_FIELDS:
        if field in values and field != "mods":
            update[field] = copy.deepcopy(values[field])
    return update


def describe_path(path: str) -> str:
    """Short label for an override path, as the Setups tab lists it."""
    labels = {
        "mods": "Mod list",
        "config.game.scenarioId": "Scenario",
        "config.game.name": "Server name",
        "config.game.admins": "Admins",
        "config.game.maxPlayers": "Max players",
        "startup_parameters": "Startup parameters",
        "max_fps": "Max FPS",
        "sat_enabled": "Server Admin Tools",
    }
    if path in labels:
        return labels[path]
    return path[len("config."):] if path.startswith("config.") else path
