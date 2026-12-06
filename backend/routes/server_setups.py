"""Server setups (issues #1 and #3): save, inherit, apply.

Paths live under /setups rather than /servers/... so they can never be
shadowed by the /servers/{server_id} routes. See services/server_setups.py for
what a setup holds and how inheritance works.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import db
from middleware.rbac import Permission, require_permission
from services import server_setups as setups
from services.audit_service import log_audit

router = APIRouter()
_require_servers = require_permission(Permission.MANAGE_SERVERS)

MAX_SETUPS = 100


class SetupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    server_id: str = Field(min_length=1)
    # None: inherit from the default setup (when there is one). "": standalone.
    parent_id: Optional[str] = None
    make_default: bool = False


class SetupUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    # "" makes the setup standalone (it keeps every value it had).
    parent_id: Optional[str] = None


class SetupFromServer(BaseModel):
    server_id: str = Field(min_length=1)


class SetupReset(BaseModel):
    path: str = Field(min_length=1)


class SetupDuplicate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class SetupApply(BaseModel):
    server_id: str = Field(min_length=1)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _all() -> Dict[str, Dict[str, Any]]:
    rows = await db.server_setups.find({}, {"_id": 0}).to_list(MAX_SETUPS)
    return {row["id"]: row for row in rows}


async def _one(setup_id: str, by_id: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    setup = by_id.get(setup_id)
    if not setup:
        raise HTTPException(status_code=404, detail="Setup not found")
    return setup


async def _server(server_id: str) -> Dict[str, Any]:
    server = await db.managed_servers.find_one({"id": server_id}, {"_id": 0})
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    return server


def _resolve(setup: Dict[str, Any], by_id: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    try:
        return setups.resolve(setup, by_id)
    except setups.SetupChainError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def resolved_setup(setup_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(setup, every value it ends up with). Used by server create too."""
    by_id = await _all()
    setup = await _one(setup_id, by_id)
    return setup, _resolve(setup, by_id)


def _summary(values: Dict[str, Any]) -> Dict[str, Any]:
    """What the Setups tab and the New Server dialog show and prefill."""
    mods = values.get("mods") or []
    summary = {
        "scenario_id": values.get("config.game.scenarioId") or "",
        "server_name": values.get("config.game.name") or "",
        "mod_count": len(mods) if isinstance(mods, list) else 0,
    }
    for field in setups.RUNTIME_FIELDS:
        if field != "mods" and field in values:
            summary[field] = values[field]
    return summary


def _response(setup: Dict[str, Any], by_id: Dict[str, Dict[str, Any]], servers: List[Dict[str, Any]]) -> Dict[str, Any]:
    parent = by_id.get(setup.get("parent_id") or "")
    try:
        values = setups.resolve(setup, by_id)
        error = ""
    except setups.SetupChainError as exc:
        values, error = {}, str(exc)
    overrides = [
        {
            "path": entry["path"],
            "label": setups.describe_path(entry["path"]),
            "removed": bool(entry.get("removed")),
            "value": entry.get("value"),
        }
        for entry in setup.get("overrides") or []
    ]
    return {
        "id": setup["id"],
        "name": setup.get("name", ""),
        "description": setup.get("description", ""),
        "is_default": bool(setup.get("is_default")),
        "parent_id": setup.get("parent_id") or "",
        "parent_name": (parent or {}).get("name", ""),
        "children": sorted(s.get("name", "") for s in by_id.values() if s.get("parent_id") == setup["id"]),
        # A standalone setup holds every value; only a child's list is "what it changes".
        "overrides": overrides if setup.get("parent_id") else [],
        "value_count": len(values),
        "summary": _summary(values),
        "servers": sorted(s.get("name", "") for s in servers if (s.get("setup") or {}).get("id") == setup["id"]),
        "error": error,
        "created_at": setup.get("created_at"),
        "updated_at": setup.get("updated_at"),
    }


async def _list_response() -> Dict[str, Any]:
    by_id = await _all()
    servers = await db.managed_servers.find({}, {"_id": 0, "id": 1, "name": 1, "setup": 1}).to_list(500)
    rows = [_response(setup, by_id, servers) for setup in by_id.values()]
    rows.sort(key=lambda row: (not row["is_default"], row["name"].lower()))
    return {"setups": rows}


async def _save(setup: Dict[str, Any]) -> None:
    setup["updated_at"] = _now()
    await db.server_setups.update_one({"id": setup["id"]}, {"$set": setup})


@router.get("/setups")
async def list_setups(current_user: dict = Depends(_require_servers)):
    return await _list_response()


@router.post("/setups", status_code=201)
async def create_setup(body: SetupCreate, current_user: dict = Depends(_require_servers)):
    """Save a server's current setup under a name."""
    by_id = await _all()
    if len(by_id) >= MAX_SETUPS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_SETUPS} setups")
    name = body.name.strip()
    if any(s.get("name", "").lower() == name.lower() for s in by_id.values()):
        raise HTTPException(status_code=409, detail="A setup with that name already exists")
    server = await _server(body.server_id)

    parent_id = body.parent_id
    if parent_id is None:
        default = next((s for s in by_id.values() if s.get("is_default")), None)
        parent_id = default["id"] if default else ""
    if parent_id:
        await _one(parent_id, by_id)

    values = setups.capture(server)
    base = _resolve(by_id[parent_id], by_id) if parent_id else {}
    now = _now()
    setup = {
        "id": f"setup_{uuid.uuid4().hex[:12]}",
        "name": name,
        "description": body.description.strip(),
        "parent_id": parent_id,
        # The first setup becomes the default: it is what the others build on.
        "is_default": body.make_default or not by_id,
        "overrides": setups.diff(values, base),
        "created_by": current_user["id"],
        "created_at": now,
        "updated_at": now,
    }
    if setup["is_default"]:
        await db.server_setups.update_many({"is_default": True}, {"$set": {"is_default": False}})
    await db.server_setups.insert_one(dict(setup))
    await log_audit(
        current_user["id"], "setup_created", "server_setup", setup["id"],
        after={"name": name, "from_server": server.get("name"), "parent_id": parent_id},
    )
    return await _list_response()


@router.patch("/setups/{setup_id}")
async def update_setup(setup_id: str, body: SetupUpdate, current_user: dict = Depends(_require_servers)):
    """Rename, describe, or change what a setup inherits from."""
    by_id = await _all()
    setup = await _one(setup_id, by_id)
    before = {k: setup.get(k) for k in ("name", "description", "parent_id")}
    if body.name is not None:
        name = body.name.strip()
        if any(s["id"] != setup_id and s.get("name", "").lower() == name.lower() for s in by_id.values()):
            raise HTTPException(status_code=409, detail="A setup with that name already exists")
        setup["name"] = name
    if body.description is not None:
        setup["description"] = body.description.strip()
    if body.parent_id is not None and body.parent_id != (setup.get("parent_id") or ""):
        if body.parent_id:
            await _one(body.parent_id, by_id)
            if setups.would_loop(setup_id, body.parent_id, by_id):
                raise HTTPException(status_code=409, detail="That would make the setups inherit from each other in a loop")
        # Same values afterwards; only what counts as "changed" moves.
        values = _resolve(setup, by_id)
        setup["parent_id"] = body.parent_id
        base = _resolve(by_id[body.parent_id], by_id) if body.parent_id else {}
        setup["overrides"] = setups.diff(values, base)
    await _save(setup)
    await log_audit(current_user["id"], "setup_updated", "server_setup", setup_id, before=before,
                    after={k: setup.get(k) for k in ("name", "description", "parent_id")})
    return await _list_response()


@router.post("/setups/{setup_id}/capture")
async def capture_setup(setup_id: str, body: SetupFromServer, current_user: dict = Depends(_require_servers)):
    """Update a setup from a server. A child keeps only what differs from its parent."""
    by_id = await _all()
    setup = await _one(setup_id, by_id)
    server = await _server(body.server_id)
    before = len(setup.get("overrides") or [])
    base = setups.resolve_parent(setup, by_id) if setup.get("parent_id") else {}
    setup["overrides"] = setups.diff(setups.capture(server), base)
    await _save(setup)
    await log_audit(
        current_user["id"], "setup_captured", "server_setup", setup_id,
        before={"overrides": before},
        after={"from_server": server.get("name"), "overrides": len(setup["overrides"])},
    )
    return await _list_response()


@router.post("/setups/{setup_id}/reset")
async def reset_setup_value(setup_id: str, body: SetupReset, current_user: dict = Depends(_require_servers)):
    """Drop one change so the value follows the parent again."""
    by_id = await _all()
    setup = await _one(setup_id, by_id)
    if not setup.get("parent_id"):
        raise HTTPException(status_code=400, detail="This setup does not inherit from another, so there is nothing to go back to")
    kept = [entry for entry in setup.get("overrides") or [] if entry.get("path") != body.path]
    if len(kept) == len(setup.get("overrides") or []):
        raise HTTPException(status_code=404, detail="That value is not changed in this setup")
    setup["overrides"] = kept
    await _save(setup)
    await log_audit(current_user["id"], "setup_value_reset", "server_setup", setup_id, after={"path": body.path})
    return await _list_response()


@router.post("/setups/{setup_id}/default")
async def make_default_setup(setup_id: str, current_user: dict = Depends(_require_servers)):
    by_id = await _all()
    await _one(setup_id, by_id)
    await db.server_setups.update_many({"is_default": True}, {"$set": {"is_default": False}})
    await db.server_setups.update_one({"id": setup_id}, {"$set": {"is_default": True, "updated_at": _now()}})
    await log_audit(current_user["id"], "setup_made_default", "server_setup", setup_id)
    return await _list_response()


@router.post("/setups/{setup_id}/duplicate", status_code=201)
async def duplicate_setup(setup_id: str, body: SetupDuplicate, current_user: dict = Depends(_require_servers)):
    """A copy with the same parent and the same changes."""
    by_id = await _all()
    setup = await _one(setup_id, by_id)
    if len(by_id) >= MAX_SETUPS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_SETUPS} setups")
    name = body.name.strip()
    if any(s.get("name", "").lower() == name.lower() for s in by_id.values()):
        raise HTTPException(status_code=409, detail="A setup with that name already exists")
    now = _now()
    copy = {
        "id": f"setup_{uuid.uuid4().hex[:12]}",
        "name": name,
        "description": setup.get("description", ""),
        "parent_id": setup.get("parent_id") or "",
        "is_default": False,
        "overrides": setup.get("overrides") or [],
        "created_by": current_user["id"],
        "created_at": now,
        "updated_at": now,
    }
    await db.server_setups.insert_one(dict(copy))
    await log_audit(current_user["id"], "setup_duplicated", "server_setup", copy["id"], after={"from": setup.get("name"), "name": name})
    return await _list_response()


@router.delete("/setups/{setup_id}")
async def delete_setup(setup_id: str, current_user: dict = Depends(_require_servers)):
    """Delete a setup. Setups that inherited from it keep every value they had."""
    by_id = await _all()
    setup = await _one(setup_id, by_id)
    new_parent = setup.get("parent_id") or ""
    for child in [s for s in by_id.values() if s.get("parent_id") == setup_id]:
        values = _resolve(child, by_id)
        base = _resolve(by_id[new_parent], by_id) if new_parent else {}
        child["parent_id"] = new_parent
        child["overrides"] = setups.diff(values, base)
        await _save(child)
    await db.server_setups.delete_one({"id": setup_id})
    await db.managed_servers.update_many({"setup.id": setup_id}, {"$unset": {"setup": ""}})
    await log_audit(current_user["id"], "setup_deleted", "server_setup", setup_id, before={"name": setup.get("name")})
    return await _list_response()


@router.post("/setups/{setup_id}/apply")
async def apply_setup(setup_id: str, body: SetupApply, current_user: dict = Depends(_require_servers)):
    """Load a setup onto a server through the normal config save.

    The server keeps its ports, addresses, RCON and passwords. Like any config
    save, the server uses it from its next start.
    """
    from models.server import ServerUpdate
    from routes.servers import update_server

    setup, values = await resolved_setup(setup_id)
    server = await _server(body.server_id)
    if not values:
        raise HTTPException(status_code=400, detail="This setup is empty")
    result = await update_server(body.server_id, ServerUpdate(**setups.server_update(values, server)), current_user)
    applied = {"id": setup_id, "name": setup.get("name", ""), "applied_at": _now()}
    await db.managed_servers.update_one({"id": body.server_id}, {"$set": {"setup": applied}})
    await log_audit(current_user["id"], "setup_applied", "server", body.server_id, after={"setup": setup.get("name")})
    return {
        "message": f"{setup.get('name')} loaded onto {server.get('name')}.",
        "needs_reconfigure": bool(result.get("needs_reconfigure")) if isinstance(result, dict) else False,
        "setup": applied,
    }
