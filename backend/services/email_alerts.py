"""Server-down alerts by email.

The webhook alert loop decides WHEN a server went down (see
``services.webhook_alerts``); this module sends the same alert by email to the
addresses on the Integrations tab, with the crash analysis's root cause in the
body so an admin can tell from their inbox whether it needs them right away.

SMTP settings come from the environment (SMTP_* in .env), never from the
database, so the mail password never reaches the API or the browser.
"""

from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Dict, List, Optional

import config
from database import db
from services import email_templates

logger = logging.getLogger(__name__)

# Deliberately simple: one @, no spaces or angle brackets, a dot in the
# domain. The SMTP server is the real judge; this only catches typos and
# keeps header-breaking characters out.
EMAIL_RE = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")
MAX_RECIPIENTS = 20
SMTP_TIMEOUT_SECONDS = 20


def is_valid_address(address: str) -> bool:
    return len(address) <= 254 and bool(EMAIL_RE.match(address))


def smtp_configured() -> bool:
    return bool(config.SMTP_HOST and sender_address())


def sender_address() -> str:
    return config.SMTP_FROM or config.SMTP_USERNAME


def _one_line(value: Any, limit: int = 300) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _subject(alert: Dict[str, Any], diagnosis: Optional[Dict[str, Any]]) -> str:
    name = _one_line(alert.get("name") or alert.get("id"), 120)
    subject = f"[Garrison] {name}: {email_templates.status_label(str(alert.get('status') or ''))}"
    primary = (diagnosis or {}).get("primary")
    if primary and primary.get("title"):
        subject += f" ({_one_line(primary['title'], 80)})"
    return subject


def _compose(alert: Dict[str, Any], diagnosis: Optional[Dict[str, Any]], *, test: bool = False) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender_address()
    message.set_content(email_templates.render_text(alert, diagnosis, config.SITE_URL, test=test))
    logo = email_templates.logo_png()
    message.add_alternative(
        email_templates.render_html(alert, diagnosis, config.SITE_URL, test=test, logo=logo is not None),
        subtype="html",
    )
    if logo is not None:
        # Inline (cid:) rather than a URL: shows without "load images" and
        # works when the panel is not reachable from the internet.
        message.get_body(("html",)).add_related(
            logo, "image", "png", cid=f"<{email_templates.LOGO_CID}>", filename="garrison.png", disposition="inline",
        )
    return message


def build_message(alert: Dict[str, Any], diagnosis: Optional[Dict[str, Any]], recipients: List[str]) -> EmailMessage:
    message = _compose(alert, diagnosis)
    message["Subject"] = _subject(alert, diagnosis)
    # One email to many admins: Bcc keeps their addresses from each other.
    message["To"] = sender_address()
    message["Bcc"] = ", ".join(recipients)
    return message


def build_test_message(recipient: str) -> EmailMessage:
    """A sample alert in the real layout, marked as a test."""
    message = _compose(email_templates.SAMPLE_ALERT, email_templates.SAMPLE_DIAGNOSIS, test=True)
    message["Subject"] = "[Garrison] Test alert: this is what a crash alert looks like"
    message["To"] = recipient
    return message


def _send_sync(message: EmailMessage) -> None:
    security = config.SMTP_SECURITY
    context = ssl.create_default_context()
    if security == "ssl":
        client: smtplib.SMTP = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS, context=context)
    else:
        client = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS)
    with client:
        if security == "starttls":
            client.starttls(context=context)
        if config.SMTP_USERNAME:
            client.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
        client.send_message(message)


async def send(message: EmailMessage) -> None:
    """Send one message. Raises on failure; callers decide what to report."""
    if not smtp_configured():
        raise RuntimeError("SMTP is not configured")
    await asyncio.to_thread(_send_sync, message)


def describe_smtp_error(exc: BaseException) -> str:
    """A message an admin can act on, without echoing credentials."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "The mail server refused the username or password. For Gmail, use an app password."
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "The mail server refused the recipient address."
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "The mail server refused the sender address (SMTP_FROM)."
    # SSLError and every SMTPException are OSErrors too: test them first.
    if isinstance(exc, ssl.SSLError):
        return "TLS failed. Check SMTP_SECURITY matches the port (starttls for 587, ssl for 465)."
    if isinstance(exc, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        return "The mail server closed the connection. Check SMTP_HOST, SMTP_PORT and SMTP_SECURITY."
    if isinstance(exc, smtplib.SMTPException):
        return f"The mail server answered with an error: {_one_line(exc, 200)}"
    if isinstance(exc, OSError):
        return "Could not connect to the mail server. Check SMTP_HOST, SMTP_PORT and SMTP_SECURITY."
    if isinstance(exc, RuntimeError) and "not configured" in str(exc):
        return "Email is not set up. Set SMTP_HOST and SMTP_USERNAME (or SMTP_FROM) in .env."
    return "Sending failed. See the panel log for details."


async def _recipients() -> List[str]:
    rows = await db.alert_emails.find({"enabled": {"$ne": False}}, {"_id": 0, "address": 1}).to_list(MAX_RECIPIENTS)
    return [row["address"] for row in rows if row.get("address")]


async def diagnose(server_id: str) -> Optional[Dict[str, Any]]:
    """The crash analysis for a server that just went down. Never raises."""
    try:
        from services import crash_analysis

        server = await db.managed_servers.find_one({"id": server_id}, {"_id": 0})
        if not server:
            return None
        result = await asyncio.to_thread(crash_analysis.diagnose_server, server, running=False)
        diagnosis = result.get("diagnosis")
        if diagnosis and diagnosis.get("stale"):
            # The newest failed session is older than a boot that came
            # online, so it describes an earlier crash, not this one. Saying
            # "no cause found" beats naming the wrong cause.
            return None
        if diagnosis:
            # Workshop names and database-backed fixes, as the Diagnosis tab shows.
            from routes.servers_diagnosis import _enrich

            try:
                diagnosis = await _enrich(server, diagnosis)
            except Exception:
                logger.debug("Diagnosis enrichment for the alert email failed", exc_info=True)
        return diagnosis
    except Exception:
        logger.warning("Crash analysis for the alert email failed", exc_info=True)
        return None


async def deliver(alerts: List[Dict[str, Any]]) -> int:
    """Email every alert to every enabled address. Returns messages sent."""
    if not alerts or not smtp_configured():
        return 0
    recipients = await _recipients()
    if not recipients:
        return 0
    sent = 0
    for alert in alerts:
        diagnosis = alert["diagnosis"] if "diagnosis" in alert else await diagnose(alert["id"])
        try:
            await send(build_message(alert, diagnosis, recipients))
            sent += 1
        except Exception as exc:
            logger.warning("Alert email for %s not sent: %s", alert.get("name"), describe_smtp_error(exc))
    return sent
