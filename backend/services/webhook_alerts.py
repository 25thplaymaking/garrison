"""Server-down alerts to the webhooks set up on the Integrations tab.

Every minute the loop compares each server's status with the last pass and
posts one alert when a server ENTERS a failed state; it does not repeat while
the server stays down. The JSON body carries `content` and an `embeds` card
(what a Discord webhook shows: the crash analysis's likely cause, mods
involved and suggested fix) plus structured fields for any other receiver.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

import httpx

import config
from database import db
from services.email_templates import SAMPLE_ALERT, SAMPLE_DIAGNOSIS, mod_notes, status_label

logger = logging.getLogger(__name__)

UNHEALTHY_STATES = {"error", "failed", "crashed", "crash_loop"}


def detect_down_transitions(
    servers: List[Dict[str, Any]],
    last_status: Dict[str, str],
) -> tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Return (servers that just went down, updated status map). Pure."""
    alerts: List[Dict[str, Any]] = []
    new_last = dict(last_status)
    for server in servers:
        sid = str(server.get("id") or "")
        if not sid:
            continue
        status = str(server.get("status") or "").lower()
        previous = last_status.get(sid)
        # The first pass after a panel restart only records state: a server
        # that was already down before the restart is not news.
        if previous is not None and status in UNHEALTHY_STATES and previous not in UNHEALTHY_STATES:
            alerts.append({"id": sid, "name": server.get("name") or sid, "status": status})
        new_last[sid] = status
    return alerts, new_last


# Discord embed limits (title 256, description 4096, field value 1024).
EMBED_RED = 0xF87171
EMBED_AMBER = 0xFBBF24
MAX_EMBED_MODS = 6


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _md(value: Any, limit: int = 200) -> str:
    """Text safe inside Discord markdown: no formatting or link tricks."""
    text = _clip(value, limit)
    for char in ("\\", "*", "_", "~", "`", "|", ">", "[", "]", "(", ")", "#"):
        text = text.replace(char, "\\" + char)
    return text


def _code(value: Any, limit: int) -> str:
    return _clip(value, limit).replace("`", "\u02cb")


def _embed(alert: Dict[str, Any], diagnosis: Dict[str, Any] | None, site_url: str, now: datetime) -> Dict[str, Any]:
    label = status_label(str(alert.get("status") or ""))
    primary = (diagnosis or {}).get("primary")
    culprits = (diagnosis or {}).get("culprits") or []
    actions = (diagnosis or {}).get("actions") or []
    repeats = (diagnosis or {}).get("repeat_count") or 0

    if primary:
        description = f"**Likely cause: {_md(primary.get('title'), 200)}**"
        if primary.get("summary"):
            description += f"\n```\n{_code(primary['summary'], 600)}\n```"
        if primary.get("explanation"):
            description += f"\n{_md(primary['explanation'], 400)}"
    else:
        description = "**No cause found in the logs.** The server's Diagnosis tab has the full console and crash logs."

    fields = [
        {"name": "Status", "value": label, "inline": True},
        # Discord shows <t:...> in each reader's own time zone.
        {"name": "Went down", "value": f"<t:{int(now.timestamp())}:f>", "inline": True},
        {"name": "Failed starts", "value": f"{repeats} in a row" if repeats > 1 else "1", "inline": True},
    ]
    if primary and culprits:
        lines = []
        for culprit in culprits[:MAX_EMBED_MODS]:
            name = _md(culprit.get("name") or culprit.get("mod_id"), 60)
            url = str(culprit.get("workshop_url") or "")
            title = f"[{name}]({url})" if url.startswith("https://") and " " not in url and ")" not in url else f"**{name}**"
            notes = " · ".join(_md(note, 80) for note in mod_notes(culprit))
            lines.append(f"\u2022 {title} `{_code(culprit.get('mod_id'), 24)}`" + (f"\n\u2003{notes}" if notes else ""))
        if len(culprits) > MAX_EMBED_MODS:
            lines.append(f"and {len(culprits) - MAX_EMBED_MODS} more on the Diagnosis tab")
        fields.append({"name": "Mods involved", "value": _clip_block("\n".join(lines), 1024), "inline": False})
    if primary and actions and actions[0].get("label"):
        value = f"\u2705 **{_md(actions[0]['label'], 200)}**"
        if actions[0].get("detail"):
            value += f"\n{_md(actions[0]['detail'], 300)}"
        fields.append({"name": "Suggested fix", "value": _clip_block(value, 1024), "inline": False})

    embed: Dict[str, Any] = {
        "author": {"name": "GARRISON \u00b7 SERVER ALERT"},
        "title": _clip(alert.get("name") or alert.get("id"), 250),
        "description": description,
        "color": EMBED_RED,
        "fields": fields,
        "footer": {"text": "Garrison"},
        "timestamp": now.isoformat(),
    }
    if site_url and alert.get("id"):
        embed["url"] = f"{site_url}/servers/{alert['id']}"
    return embed


def _clip_block(text: str, limit: int) -> str:
    """Trim multi-line text to a limit without splitting a line."""
    if len(text) <= limit:
        return text
    kept = []
    for line in text.split("\n"):
        if len("\n".join(kept + [line])) > limit - 2:
            break
        kept.append(line)
    return "\n".join(kept + ["\u2026"])


def alert_payload(
    alert: Dict[str, Any],
    diagnosis: Dict[str, Any] | None = None,
    site_url: str | None = None,
    *,
    test: bool = False,
) -> Dict[str, Any]:
    """Webhook body: Discord's `content` + `embeds`, and flat fields for others."""
    if diagnosis is None:
        diagnosis = alert.get("diagnosis")
    site_url = config.SITE_URL if site_url is None else site_url
    now = datetime.now(timezone.utc)
    label = status_label(str(alert.get("status") or ""))
    primary = (diagnosis or {}).get("primary") or {}
    name = _clip(alert.get("name") or alert.get("id"), 120)

    content = f"\U0001F534 **{_md(name, 120)}**: {label}"
    if primary.get("title"):
        content += f" \u2014 {_md(primary['title'], 120)}"
    embed = _embed(alert, diagnosis, site_url, now)
    if test:
        content = "\U0001F9EA **Test alert.** Nothing is down: this sample shows what a real alert looks like."
        embed["color"] = EMBED_AMBER

    return {
        "event": "test" if test else "server_down",
        "content": content,
        "embeds": [embed],
        # Mod names and log lines are untrusted: never let them ping anyone.
        "allowed_mentions": {"parse": []},
        "server_id": alert.get("id"),
        "server_name": name,
        "status": alert.get("status"),
        "cause": primary.get("title"),
        "cause_detail": primary.get("summary"),
        "mods": [
            {"mod_id": c.get("mod_id"), "name": c.get("name"), "notes": mod_notes(c)}
            for c in ((diagnosis or {}).get("culprits") or [])[:MAX_EMBED_MODS]
        ] if primary else [],
        "suggested_fix": (((diagnosis or {}).get("actions") or [{}])[0].get("label")) if primary else None,
        "timestamp": now.isoformat(),
    }


def sample_payload() -> Dict[str, Any]:
    """The Test button's body: a sample alert in the real layout."""
    return alert_payload(SAMPLE_ALERT, SAMPLE_DIAGNOSIS, "", test=True)


async def deliver(alerts: List[Dict[str, Any]]) -> int:
    """POST every alert to every enabled webhook. Returns successful posts."""
    if not alerts:
        return 0
    hooks = await db.server_webhooks.find({"enabled": {"$ne": False}}, {"_id": 0, "url": 1, "name": 1}).to_list(50)
    sent = 0
    async with httpx.AsyncClient(timeout=10.0) as client:
        for alert in alerts:
            body = alert_payload(alert)
            for hook in hooks:
                try:
                    response = await client.post(hook["url"], json=body)
                    if response.status_code < 300:
                        sent += 1
                    else:
                        logger.warning("Webhook %s answered %s", hook.get("name"), response.status_code)
                except Exception as exc:
                    logger.warning("Webhook %s unreachable: %s", hook.get("name"), exc)
    return sent


async def webhook_alert_loop(interval: int = 60) -> None:
    last_status: Dict[str, str] = {}
    while True:
        try:
            servers = await db.managed_servers.find({}, {"_id": 0, "id": 1, "name": 1, "status": 1}).to_list(500)
            alerts, last_status = detect_down_transitions(servers, last_status)
            if alerts:
                from services import email_alerts

                # Analyse each crash once; both channels show the result.
                for alert in alerts:
                    alert["diagnosis"] = await email_alerts.diagnose(alert["id"])
                # Each channel fails on its own: a dead webhook must not
                # stop the email, nor the reverse.
                for channel in (deliver, email_alerts.deliver):
                    try:
                        await channel(alerts)
                    except Exception:
                        logger.exception("alert delivery via %s failed", channel.__module__)
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            break
        except Exception:  # pragma: no cover - the loop must survive a bad pass
            logger.exception("webhook alert pass failed")
            await asyncio.sleep(interval)
