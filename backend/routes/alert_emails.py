"""Addresses that receive server-down alerts by email (Integrations tab).

Paths live under /alerts/email rather than /servers/... so they can never be
shadowed by the /servers/{server_id} routes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from database import db
from middleware.rbac import Permission, require_permission
from services import email_alerts
from services.audit_service import log_audit

router = APIRouter()
_require_servers = require_permission(Permission.MANAGE_SERVERS)


class AlertEmailCreate(BaseModel):
    address: str = Field(min_length=3, max_length=254)

    @field_validator("address")
    @classmethod
    def _valid(cls, value: str) -> str:
        value = value.strip()
        if not email_alerts.is_valid_address(value):
            raise ValueError("Enter a valid email address")
        return value


def _status() -> dict:
    return {
        "configured": email_alerts.smtp_configured(),
        "sender": email_alerts.sender_address() if email_alerts.smtp_configured() else "",
    }


@router.get("/alerts/email")
async def list_alert_emails(current_user: dict = Depends(_require_servers)):
    """Whether SMTP is set up, and the addresses that get alerts."""
    rows = await db.alert_emails.find({}, {"_id": 0}).to_list(email_alerts.MAX_RECIPIENTS)
    return {**_status(), "recipients": rows}


@router.post("/alerts/email", status_code=201)
async def add_alert_email(body: AlertEmailCreate, current_user: dict = Depends(_require_servers)):
    address = body.address
    existing = await db.alert_emails.find({}, {"_id": 0, "address": 1}).to_list(email_alerts.MAX_RECIPIENTS + 1)
    if any(str(row.get("address", "")).lower() == address.lower() for row in existing):
        raise HTTPException(status_code=409, detail="That address is already on the list")
    if len(existing) >= email_alerts.MAX_RECIPIENTS:
        raise HTTPException(status_code=400, detail=f"At most {email_alerts.MAX_RECIPIENTS} addresses")
    doc = {
        "id": f"ae_{uuid.uuid4().hex[:12]}",
        "address": address,
        "enabled": True,
        "created_by": current_user["id"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.alert_emails.insert_one(doc)
    doc.pop("_id", None)
    await log_audit(current_user["id"], "alert_email_added", "alert_email", doc["id"], after={"address": address})
    return doc


@router.delete("/alerts/email/{entry_id}")
async def delete_alert_email(entry_id: str, current_user: dict = Depends(_require_servers)):
    entry = await db.alert_emails.find_one({"id": entry_id}, {"_id": 0})
    if not entry:
        raise HTTPException(status_code=404, detail="Address not found")
    await db.alert_emails.delete_one({"id": entry_id})
    await log_audit(current_user["id"], "alert_email_removed", "alert_email", entry_id, before={"address": entry.get("address")})
    return {"message": "Address removed", "id": entry_id}


@router.post("/alerts/email/{entry_id}/test")
async def test_alert_email(entry_id: str, current_user: dict = Depends(_require_servers)):
    """Send a test email to one address and report what the mail server said."""
    entry = await db.alert_emails.find_one({"id": entry_id}, {"_id": 0})
    if not entry:
        raise HTTPException(status_code=404, detail="Address not found")
    if not email_alerts.smtp_configured():
        raise HTTPException(status_code=400, detail=email_alerts.describe_smtp_error(RuntimeError("SMTP is not configured")))
    try:
        await email_alerts.send(email_alerts.build_test_message(entry["address"]))
    except Exception as exc:
        email_alerts.logger.warning("Test alert email failed", exc_info=True)
        return {"ok": False, "message": email_alerts.describe_smtp_error(exc)}
    return {"ok": True, "message": f"Test sent to {entry['address']}. Check the inbox (and spam folder)."}

