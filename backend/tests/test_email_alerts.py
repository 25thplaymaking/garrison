"""Server-down alerts by email: message content, delivery and the test route."""
import asyncio
import smtplib
import ssl

import pytest

import services.email_alerts as ea
from tests.memory_db import MemoryDb

DIAGNOSIS = {
    "primary": {"kind": "missing_class", "title": "Missing dependency", "summary": "Class Foo was not found."},
    "culprits": [{"mod_id": "ABC123", "name": "Cool Mod"}],
    "actions": [{"type": "add_mods", "label": "Add Base Mod to the mod list"}],
    "repeat_count": 3,
}


@pytest.fixture
def smtp(monkeypatch):
    """SMTP configured, with sent messages captured instead of sent."""
    monkeypatch.setattr(ea.config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(ea.config, "SMTP_USERNAME", "alerts@example.com")
    monkeypatch.setattr(ea.config, "SMTP_FROM", "")
    monkeypatch.setattr(ea.config, "SITE_URL", "https://panel.example.com")
    outbox = []
    monkeypatch.setattr(ea, "_send_sync", outbox.append)
    return outbox


def test_valid_addresses():
    assert ea.is_valid_address("admin@example.com")
    for bad in ("admin", "a@b", "a b@example.com", "a@example.com\nBcc: x@y.z", "<a@example.com>"):
        assert not ea.is_valid_address(bad), bad


def _parts(msg):
    return msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()


def test_both_parts_carry_cause_mods_fix_and_repeats(smtp):
    msg = ea.build_message({"id": "srv1", "name": "Alpha", "status": "crashed"}, DIAGNOSIS, ["a@x.com"])
    for body in _parts(msg):
        assert "Missing dependency" in body and "Class Foo" in body
        assert "Cool Mod" in body and "ABC123" in body
        assert "Add Base Mod" in body
        assert "last 3 starts" in body or "3 in a row" in body
        assert "https://panel.example.com/servers/srv1" in body


def test_mod_update_is_called_out():
    culprit = {"mod_id": "M1", "name": "Med", "updated_this_session": True, "previous_version": "1.0", "installed_version": "1.1",
               "in_mod_list": False, "listed_dependents": [{"mod_id": "M2", "name": "Big Pack"}]}
    notes = ea.email_templates.mod_notes(culprit)
    assert notes == ["Updated 1.0 → 1.1", "Not in the mod list", "Needed by Big Pack"]


def test_message_uses_bcc_and_a_descriptive_subject(smtp):
    msg = ea.build_message({"id": "srv1", "name": "Alpha", "status": "crash_loop"}, DIAGNOSIS, ["a@x.com", "b@y.com"])
    assert msg["Subject"] == "[Garrison] Alpha: Crash loop (Missing dependency)"
    assert msg["From"] == "alerts@example.com"
    assert "a@x.com" not in msg["To"] and "a@x.com" in msg["Bcc"]


def test_html_escapes_log_and_mod_text(smtp):
    hostile = {
        "primary": {"title": "<script>alert(1)</script>", "summary": "a & b"},
        "culprits": [{"mod_id": "X", "name": "<img src=x>", "workshop_url": "javascript:alert(1)"}],
    }
    _, html_body = _parts(ea.build_message({"id": "s", "name": "<b>Srv</b>", "status": "error"}, hostile, ["a@x.com"]))
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
    assert "<img src=x>" not in html_body and "<b>Srv</b>" not in html_body
    assert "javascript:" not in html_body


def test_server_name_cannot_inject_headers(smtp):
    msg = ea.build_message({"id": "s", "name": "Evil\r\nBcc: victim@x.com", "status": "error"}, None, ["a@x.com"])
    assert "\n" not in msg["Subject"]
    assert "victim" not in msg["Bcc"]


def test_no_diagnosis_says_so(smtp):
    text, html_body = _parts(ea.build_message({"id": "s", "name": "A", "status": "error"}, None, ["a@x.com"]))
    assert "No cause was found" in text and "No cause found" in html_body


def test_no_link_without_site_url(smtp, monkeypatch):
    monkeypatch.setattr(ea.config, "SITE_URL", "")
    text, html_body = _parts(ea.build_message({"id": "s", "name": "A", "status": "error"}, DIAGNOSIS, ["a@x.com"]))
    assert "Open in Garrison" not in text and "Open in Garrison" not in html_body


def test_test_email_is_a_marked_sample_alert(smtp):
    msg = ea.build_test_message("a@example.com")
    text, html_body = _parts(msg)
    assert msg["To"] == "a@example.com" and "Test" in msg["Subject"]
    assert text.startswith("TEST") and "Test email." in html_body
    assert "Example Medical Mod" in html_body and "Updated 1.4.2" in html_body


def test_not_configured_sends_nothing(monkeypatch):
    monkeypatch.setattr(ea.config, "SMTP_HOST", "")
    called = []
    monkeypatch.setattr(ea, "_send_sync", called.append)
    assert asyncio.run(ea.deliver([{"id": "s", "name": "A", "status": "error"}])) == 0
    assert called == []


def test_deliver_emails_enabled_recipients_with_the_diagnosis(smtp, monkeypatch):
    monkeypatch.setattr(ea, "db", MemoryDb(alert_emails=[
        {"id": "1", "address": "on@example.com", "enabled": True},
        {"id": "2", "address": "off@example.com", "enabled": False},
    ]))

    async def fake_diagnose(server_id):
        return DIAGNOSIS

    monkeypatch.setattr(ea, "diagnose", fake_diagnose)
    sent = asyncio.run(ea.deliver([{"id": "s", "name": "Alpha", "status": "crashed"}]))
    assert sent == 1
    assert smtp[0]["Bcc"] == "on@example.com"
    assert "Cool Mod" in _parts(smtp[0])[0]


def test_a_failed_send_is_logged_not_raised(smtp, monkeypatch):
    monkeypatch.setattr(ea, "db", MemoryDb(alert_emails=[{"id": "1", "address": "a@example.com"}]))

    async def no_diagnosis(server_id):
        return None

    def refuse(_msg):
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(ea, "diagnose", no_diagnosis)
    monkeypatch.setattr(ea, "_send_sync", refuse)
    assert asyncio.run(ea.deliver([{"id": "s", "name": "A", "status": "error"}])) == 0


def test_diagnose_never_raises(monkeypatch):
    class Broken:
        async def find_one(self, *a, **k):
            raise RuntimeError("db down")

    monkeypatch.setattr(ea, "db", type("D", (), {"managed_servers": Broken()})())
    assert asyncio.run(ea.diagnose("s")) is None


@pytest.mark.parametrize("stale, expect_cause", [(True, False), (False, True)])
def test_diagnose_skips_an_earlier_crash(monkeypatch, stale, expect_cause):
    """A failed session from before a boot that came online is not this crash."""
    import routes.servers_diagnosis as diag_routes
    from services import crash_analysis

    monkeypatch.setattr(ea, "db", MemoryDb(managed_servers=[{"id": "s", "name": "A"}]))
    monkeypatch.setattr(
        crash_analysis, "diagnose_server",
        lambda server, running=False: {"diagnosis": {**DIAGNOSIS, "stale": stale}},
    )

    async def enrich(server, diagnosis):
        return diagnosis

    monkeypatch.setattr(diag_routes, "_enrich", enrich)
    result = asyncio.run(ea.diagnose("s"))
    assert (result is not None and result["primary"]["title"] == "Missing dependency") is expect_cause


@pytest.mark.parametrize("exc, phrase", [
    (smtplib.SMTPAuthenticationError(535, b"no"), "app password"),
    (ssl.SSLError("wrong version"), "TLS failed"),
    (smtplib.SMTPServerDisconnected("bye"), "closed the connection"),
    (ConnectionRefusedError(), "Could not connect"),
    (smtplib.SMTPRecipientsRefused({}), "recipient"),
    (RuntimeError("SMTP is not configured"), "not set up"),
])
def test_errors_are_explained(exc, phrase):
    assert phrase in ea.describe_smtp_error(exc)


def test_test_route_reports_failure_without_raising(smtp, monkeypatch):
    import routes.alert_emails as routes

    db = MemoryDb(alert_emails=[{"id": "ae_1", "address": "a@example.com"}])
    monkeypatch.setattr(routes, "db", db)

    def refuse(_msg):
        raise smtplib.SMTPAuthenticationError(535, b"no")

    monkeypatch.setattr(ea, "_send_sync", refuse)
    result = asyncio.run(routes.test_alert_email("ae_1", current_user={"id": "u"}))
    assert result["ok"] is False and "app password" in result["message"]

    monkeypatch.setattr(ea, "_send_sync", smtp.append)
    result = asyncio.run(routes.test_alert_email("ae_1", current_user={"id": "u"}))
    assert result["ok"] is True and smtp[-1]["To"] == "a@example.com"


def test_add_route_rejects_duplicates_case_insensitively(monkeypatch):
    from fastapi import HTTPException

    import routes.alert_emails as routes

    monkeypatch.setattr(routes, "db", MemoryDb(alert_emails=[{"id": "ae_1", "address": "Admin@Example.com"}]))

    async def no_audit(*a, **k):
        return {}

    monkeypatch.setattr(routes, "log_audit", no_audit)
    with pytest.raises(HTTPException) as err:
        asyncio.run(routes.add_alert_email(routes.AlertEmailCreate(address="admin@example.com"), current_user={"id": "u"}))
    assert err.value.status_code == 409
    added = asyncio.run(routes.add_alert_email(routes.AlertEmailCreate(address="ops@example.com"), current_user={"id": "u"}))
    assert added["address"] == "ops@example.com" and added["enabled"] is True
