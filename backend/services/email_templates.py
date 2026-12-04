"""HTML and plain-text bodies for alert emails.

Email clients ignore most CSS, so the HTML is table-based with inline styles
(plus one media query for phones, which Gmail and Apple Mail honour). Every
value from a server, mod or log goes through ``_e`` (HTML-escaped).
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

STATUS_LABELS = {
    "crashed": "Crashed",
    "crash_loop": "Crash loop",
    "failed": "Failed to start",
    "error": "Error",
}

MAX_MODS = 6

# A realistic diagnosis for the Test button, so the test shows the real layout.
SAMPLE_ALERT = {"id": "", "name": "Example server", "status": "crashed"}
SAMPLE_DIAGNOSIS = {
    "primary": {
        "title": "A mod is missing a dependency",
        "summary": "Script class 'ACE_MedicalComponent' was not found while loading the world.",
        "explanation": "A mod references code from another mod that is not loaded. This usually happens when a mod update adds a new dependency.",
    },
    "culprits": [
        {
            "mod_id": "5DBD560C5148E1DA",
            "name": "Example Medical Mod",
            "updated_this_session": True,
            "previous_version": "1.4.2",
            "installed_version": "1.5.0",
            "in_mod_list": True,
            "workshop_url": "https://reforger.armaplatform.com/workshop/5DBD560C5148E1DA",
        },
    ],
    "actions": [{"label": "Add ACE Core to the mod list", "detail": "The updated mod now requires it."}],
    "repeat_count": 2,
}


def _e(value: Any) -> str:
    return html.escape(" ".join(str(value or "").split()), quote=True)


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status.replace("_", " ").capitalize() or "Down")


def _when(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")


def mod_notes(culprit: Dict[str, Any]) -> List[str]:
    """Short facts about one mod, most useful first."""
    notes = []
    if culprit.get("updated_this_session"):
        before, after = culprit.get("previous_version"), culprit.get("installed_version")
        notes.append(f"Updated {before} → {after}" if before and after else "Updated just before the crash")
    if culprit.get("in_mod_list") is False:
        notes.append("Not in the mod list")
    dependents = [d.get("name") or d.get("mod_id") for d in culprit.get("listed_dependents") or []]
    if dependents:
        notes.append("Needed by " + ", ".join(_clip(d, 40) for d in dependents[:3]))
    return notes


# ── Plain text ────────────────────────────────────────────────────────────────

def render_text(alert: Dict[str, Any], diagnosis: Optional[Dict[str, Any]], site_url: str = "", *, test: bool = False) -> str:
    name = _clip(alert.get("name") or alert.get("id"), 120)
    lines: List[str] = []
    if test:
        lines += ["TEST: nothing is down. This shows what a real alert looks like.", ""]
    lines += [f"{name}: {status_label(str(alert.get('status') or ''))}", f"Went down at {_when()}"]
    repeats = (diagnosis or {}).get("repeat_count") or 0
    if repeats > 1:
        lines.append(f"Failed on the last {repeats} starts.")
    lines.append("")

    primary = (diagnosis or {}).get("primary")
    if primary:
        lines.append(f"LIKELY CAUSE: {_clip(primary.get('title'), 200)}")
        if primary.get("summary"):
            lines.append(_clip(primary["summary"], 600))
        if primary.get("explanation"):
            lines.append(_clip(primary["explanation"], 400))
        culprits = (diagnosis or {}).get("culprits") or []
        if culprits:
            lines += ["", "MODS INVOLVED"]
            for culprit in culprits[:MAX_MODS]:
                notes = mod_notes(culprit)
                label = _clip(culprit.get("name") or culprit.get("mod_id"), 80)
                lines.append(f"- {label} ({culprit.get('mod_id')})" + (f": {'; '.join(notes)}" if notes else ""))
        actions = (diagnosis or {}).get("actions") or []
        if actions and actions[0].get("label"):
            lines += ["", f"SUGGESTED FIX: {_clip(actions[0]['label'], 200)}"]
            if actions[0].get("detail"):
                lines.append(_clip(actions[0]["detail"], 300))
    else:
        lines.append("No cause was found in the logs. The server's Diagnosis tab has the full logs.")

    if site_url and alert.get("id"):
        lines += ["", f"Open in Garrison: {site_url}/servers/{alert['id']}"]
    lines += ["", "--", "Sent by Garrison because this address is on the alert list (Integrations tab)."]
    return "\n".join(lines)


# ── HTML ──────────────────────────────────────────────────────────────────────
# Garrison's own look: tracer orange on gunmetal, Saira Condensed headings,
# IBM Plex for text and machine data (mail apps without those fonts fall back
# to Arial Narrow / system sans / Consolas). Backgrounds run edge to edge so
# the alert reads like the panel, not a card floating on grey.

LOGO_CID = "garrison-mark"
LOGO_PATH = Path(__file__).with_name("assets") / "garrison-mark.png"

DEEP = "#0a0c0e"
SURFACE = "#0f1215"
CARD = "#14181c"
PANEL = "#171c21"
LINE = "#272e35"
LINE_STRONG = "#38414a"
BRIGHT = "#f0f3f5"
FG = "#d4d8dc"
SOFT = "#c0c6cc"
MUTED = "#9aa2aa"
DIM = "#87909a"
BRAND = "#e8833a"
BRAND_LIGHT = "#f4a261"
RED, RED_LINE, RED_BG = "#f87171", "#7f1d1d", "#1c1012"
AMBER, AMBER_LINE, AMBER_BG = "#fbbf24", "#78350f", "#1d170d"
GREEN, GREEN_LINE, GREEN_BG = "#4ade80", "#14532d", "#0e1a13"

HEADING = "'Saira Condensed','Arial Narrow',Arial,sans-serif"
BODY = "'IBM Plex Sans','Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "'IBM Plex Mono',Consolas,Menlo,monospace"

_STYLE = f"""
@media (max-width:620px) {{
  .pad {{ padding-left:20px !important; padding-right:20px !important; }}
  .stat {{ display:block !important; width:auto !important; border-left:0 !important; border-top:1px solid {LINE} !important; }}
  .stat-first {{ border-top:0 !important; }}
  .title {{ font-size:30px !important; }}
  .tags {{ display:block !important; text-align:left !important; padding:8px 0 0 !important; }}
}}
a {{ color:{BRAND_LIGHT}; }}
"""


def logo_png() -> Optional[bytes]:
    try:
        return LOGO_PATH.read_bytes()
    except OSError:
        return None


def _label(text: str, color: str = BRAND) -> str:
    return (
        f'<div style="font-family:{HEADING};font-size:13px;font-weight:600;letter-spacing:.14em;'
        f'text-transform:uppercase;color:{color};margin:0 0 10px;">{_e(text)}</div>'
    )


def _chip(text: str, fg: str, line: str, bg: str) -> str:
    return (
        f'<span style="display:inline-block;margin:2px 0 2px 6px;padding:3px 8px;border:1px solid {line};background:{bg};'
        f'color:{fg};font-family:{MONO};font-size:11px;white-space:nowrap;">{_e(text)}</span>'
    )


def _panel(inner: str, *, accent: str = LINE, bg: str = PANEL, border: str = LINE) -> str:
    return (
        f'<tr><td class="pad" style="padding:0 40px 20px;">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background:{bg};border:1px solid {border};border-left:3px solid {accent};">'
        f'<tr><td style="padding:20px 24px;">{inner}</td></tr></table></td></tr>'
    )


def _mod_chips(culprit: Dict[str, Any]) -> str:
    chips = []
    for note in mod_notes(culprit):
        if note.startswith("Updated"):
            chips.append(_chip(note, AMBER, AMBER_LINE, AMBER_BG))
        elif note.startswith("Not in"):
            chips.append(_chip(note, RED, RED_LINE, RED_BG))
        else:
            chips.append(_chip(note, SOFT, LINE_STRONG, CARD))
    return "".join(chips)


def _mods_html(culprits: List[Dict[str, Any]]) -> str:
    rows = []
    for index, culprit in enumerate(culprits[:MAX_MODS]):
        name = _e(_clip(culprit.get("name") or culprit.get("mod_id"), 80))
        url = culprit.get("workshop_url") or ""
        title = (
            f'<a href="{_e(url)}" style="color:{BRIGHT};text-decoration:none;font-weight:600;">{name}</a>'
            if url.startswith("https://") else f'<span style="color:{BRIGHT};font-weight:600;">{name}</span>'
        )
        top = "" if index == 0 else f"border-top:1px solid {LINE};"
        rows.append(
            f'<tr><td style="padding:12px 0;{top}vertical-align:top;">'
            f'<div style="font-family:{BODY};font-size:15px;">{title}</div>'
            f'<div style="font-family:{MONO};font-size:11px;color:{DIM};margin-top:3px;">{_e(culprit.get("mod_id"))}</div></td>'
            f'<td class="tags" align="right" style="padding:12px 0;{top}vertical-align:top;">{_mod_chips(culprit)}</td></tr>'
        )
    more = len(culprits) - MAX_MODS
    if more > 0:
        rows.append(
            f'<tr><td colspan="2" style="padding:10px 0 0;border-top:1px solid {LINE};font-family:{BODY};'
            f'font-size:13px;color:{MUTED};">and {more} more on the Diagnosis tab</td></tr>'
        )
    return _panel(
        _label("Mods involved")
        + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{"".join(rows)}</table>'
    )


def _stat(label: str, value: str, color: str, *, first: bool = False) -> str:
    cls = "stat stat-first" if first else "stat"
    border = "" if first else f"border-left:1px solid {LINE};"
    return (
        f'<td class="{cls}" valign="top" style="padding:14px 18px;{border}">'
        f'<div style="font-family:{HEADING};font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:{DIM};">{_e(label)}</div>'
        f'<div style="font-family:{MONO};font-size:14px;color:{color};margin-top:4px;">{_e(value)}</div></td>'
    )


def render_html(alert: Dict[str, Any], diagnosis: Optional[Dict[str, Any]], site_url: str = "", *, test: bool = False, logo: bool = True) -> str:
    name = _clip(alert.get("name") or alert.get("id"), 120)
    label = status_label(str(alert.get("status") or ""))
    primary = (diagnosis or {}).get("primary")
    culprits = (diagnosis or {}).get("culprits") or []
    actions = (diagnosis or {}).get("actions") or []
    repeats = (diagnosis or {}).get("repeat_count") or 0
    preheader = f"{label}: {_clip(primary.get('title'), 90)}" if primary else f"{label}. No cause found in the logs."

    blocks: List[str] = []
    if test:
        blocks.append(
            f'<tr><td class="pad" style="padding:28px 40px 0;"><div style="border:1px solid {AMBER_LINE};background:{AMBER_BG};'
            f'padding:12px 16px;font-family:{BODY};font-size:14px;color:{AMBER};">'
            f"<strong>Test email.</strong> Nothing is down. This sample shows what a real alert looks like.</div></td></tr>"
        )

    # Title block
    blocks.append(
        f'<tr><td class="pad" style="padding:36px 40px 24px;">'
        f'<span style="display:inline-block;padding:4px 10px;border:1px solid {RED_LINE};background:{RED_BG};color:{RED};'
        f'font-family:{HEADING};font-size:13px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;">&#9679;&nbsp; {_e(label)}</span>'
        f'<h1 class="title" style="margin:14px 0 0;font-family:{HEADING};font-size:40px;line-height:1.1;font-weight:700;color:{BRIGHT};">{_e(name)}</h1>'
        f"</td></tr>"
    )

    # Stat strip
    stats = [_stat("Status", label, RED, first=True), _stat("Went down", _when(), FG)]
    stats.append(_stat("Failed starts", f"{repeats} in a row" if repeats > 1 else "1", AMBER if repeats > 1 else FG))
    blocks.append(
        f'<tr><td class="pad" style="padding:0 40px 28px;">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{CARD};border:1px solid {LINE};">'
        f'<tr>{"".join(stats)}</tr></table></td></tr>'
    )

    # Cause
    if primary:
        inner = _label("Likely cause") + (
            f'<div style="font-family:{HEADING};font-size:26px;line-height:1.2;font-weight:700;color:{BRAND_LIGHT};">{_e(_clip(primary.get("title"), 200))}</div>'
        )
        if primary.get("summary"):
            inner += (
                f'<div style="margin-top:14px;padding:12px 14px;background:{DEEP};border:1px solid {LINE};'
                f'font-family:{MONO};font-size:13px;line-height:1.55;color:{SOFT};">{_e(_clip(primary.get("summary"), 600))}</div>'
            )
        if primary.get("explanation"):
            inner += f'<div style="margin-top:14px;font-family:{BODY};font-size:15px;line-height:1.6;color:{MUTED};">{_e(_clip(primary.get("explanation"), 400))}</div>'
    else:
        inner = _label("Likely cause") + (
            f'<div style="font-family:{HEADING};font-size:24px;font-weight:700;color:{BRIGHT};">No cause found in the logs</div>'
            f'<div style="margin-top:10px;font-family:{BODY};font-size:15px;line-height:1.6;color:{MUTED};">The server&#39;s Diagnosis tab has the full console and crash logs.</div>'
        )
    blocks.append(_panel(inner, accent=BRAND))

    if primary and culprits:
        blocks.append(_mods_html(culprits))

    if primary and actions and actions[0].get("label"):
        detail = actions[0].get("detail")
        inner = _label("Suggested fix", GREEN) + (
            f'<div style="font-family:{BODY};font-size:16px;font-weight:600;color:{BRIGHT};">{_e(_clip(actions[0]["label"], 200))}</div>'
        )
        if detail:
            inner += f'<div style="margin-top:6px;font-family:{BODY};font-size:14px;line-height:1.6;color:{MUTED};">{_e(_clip(detail, 300))}</div>'
        blocks.append(_panel(inner, accent=GREEN, bg=GREEN_BG, border=GREEN_LINE))

    if site_url and alert.get("id"):
        href = _e(f"{site_url}/servers/{alert['id']}")
        blocks.append(
            f'<tr><td class="pad" style="padding:8px 40px 8px;">'
            f'<a href="{href}" style="display:inline-block;background:{BRAND};color:{DEEP};font-family:{HEADING};font-size:16px;'
            f'font-weight:700;letter-spacing:.12em;text-transform:uppercase;text-decoration:none;padding:13px 26px;">Open in Garrison &rarr;</a></td></tr>'
        )

    mark = (
        f'<img src="cid:{LOGO_CID}" width="34" height="34" alt="" style="display:block;border:0;">'
        if logo else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="supported-color-schemes" content="dark">
<title>{_e(name)}: {_e(label)}</title><style>{_STYLE}</style></head>
<body style="margin:0;padding:0;background:{SURFACE};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{_e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{SURFACE};">
<tr><td align="center" style="background:{DEEP};border-bottom:2px solid {BRAND};">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:820px;">
  <tr><td class="pad" style="padding:16px 40px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
      <td width="44" style="vertical-align:middle;">{mark}</td>
      <td style="vertical-align:middle;font-family:{HEADING};font-size:24px;font-weight:700;letter-spacing:.16em;color:{BRIGHT};">GARRISON</td>
      <td align="right" style="vertical-align:middle;font-family:{MONO};font-size:11px;letter-spacing:.12em;color:{DIM};">SERVER ALERT</td>
    </tr></table>
  </td></tr></table>
</td></tr>
<tr><td align="center" style="background:{SURFACE};">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:820px;">
  {"".join(blocks)}
  <tr><td style="height:28px;line-height:28px;font-size:0;">&nbsp;</td></tr>
  </table>
</td></tr>
<tr><td align="center" style="background:{DEEP};border-top:1px solid {LINE};">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:820px;">
  <tr><td class="pad" style="padding:20px 40px;font-family:{BODY};font-size:12px;line-height:1.6;color:{DIM};">
    You get this because your address is on Garrison&#39;s alert list (Integrations tab). Remove it there to stop these emails.
  </td></tr></table>
</td></tr>
</table></body></html>"""
