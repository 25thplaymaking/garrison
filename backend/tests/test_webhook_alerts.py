from services.webhook_alerts import alert_payload, detect_down_transitions


def test_first_pass_only_records_state():
    alerts, last = detect_down_transitions([{"id": "a", "name": "A", "status": "error"}], {})
    assert alerts == []
    assert last == {"a": "error"}


def test_alerts_once_when_a_server_goes_down():
    alerts, last = detect_down_transitions([{"id": "a", "name": "A", "status": "crash_loop"}], {"a": "running"})
    assert alerts == [{"id": "a", "name": "A", "status": "crash_loop"}]
    again, _ = detect_down_transitions([{"id": "a", "name": "A", "status": "error"}], last)
    assert again == []  # still down: no repeat


def test_a_clean_stop_is_not_an_alert():
    alerts, _ = detect_down_transitions([{"id": "a", "name": "A", "status": "stopped"}], {"a": "running"})
    assert alerts == []


def test_payload_is_discord_compatible():
    body = alert_payload({"id": "a", "name": "Alpha", "status": "error"})
    assert "Alpha" in body["content"] and body["event"] == "server_down"


def test_deliver_posts_each_alert_to_each_enabled_hook(monkeypatch):
    import asyncio

    import httpx

    import services.webhook_alerts as wa
    from tests.memory_db import MemoryDb

    posted = []

    def handler(request):
        posted.append((str(request.url), request.read()))
        return httpx.Response(204)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(wa.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(wa, "db", MemoryDb(server_webhooks=[
        {"id": "1", "name": "on", "url": "https://hooks.example/a", "enabled": True},
        {"id": "2", "name": "off", "url": "https://hooks.example/b", "enabled": False},
    ]))
    sent = asyncio.run(wa.deliver([{"id": "s", "name": "Alpha", "status": "error"}]))
    assert sent == 1
    assert posted[0][0] == "https://hooks.example/a"
    assert b"Alpha" in posted[0][1]


DIAGNOSIS = {
    "primary": {"title": "Missing dependency", "summary": "Class `Foo` was not found.", "explanation": "A mod needs another."},
    "culprits": [{"mod_id": "ABC123", "name": "Cool Mod", "updated_this_session": True, "previous_version": "1.0",
                  "installed_version": "1.1", "workshop_url": "https://reforger.armaplatform.com/workshop/ABC123"}],
    "actions": [{"label": "Add Base Mod to the mod list", "detail": "The update needs it."}],
    "repeat_count": 3,
}


def _field(embed, name):
    return next(f["value"] for f in embed["fields"] if f["name"] == name)


def test_embed_carries_cause_mods_fix_and_link():
    body = alert_payload({"id": "srv1", "name": "Alpha", "status": "crash_loop"}, DIAGNOSIS, "https://panel.example.com")
    embed = body["embeds"][0]
    assert body["content"].startswith("\U0001F534 **Alpha**: Crash loop") and "Missing dependency" in body["content"]
    assert embed["title"] == "Alpha" and embed["url"] == "https://panel.example.com/servers/srv1"
    assert "Missing dependency" in embed["description"] and "```" in embed["description"]
    assert _field(embed, "Status") == "Crash loop"
    assert _field(embed, "Failed starts") == "3 in a row"
    assert _field(embed, "Went down").startswith("<t:")
    mods = _field(embed, "Mods involved")
    assert "[Cool Mod](https://reforger.armaplatform.com/workshop/ABC123)" in mods and "Updated 1.0 \u2192 1.1" in mods
    assert "Add Base Mod" in _field(embed, "Suggested fix")
    assert body["cause"] == "Missing dependency" and body["suggested_fix"] == "Add Base Mod to the mod list"


def test_log_text_cannot_break_the_code_block_or_ping_anyone():
    hostile = {"primary": {"title": "@everyone **boom**", "summary": "```\n@here"},
               "culprits": [{"mod_id": "X", "name": "[click](https://evil.example)"}]}
    body = alert_payload({"id": "s", "name": "@everyone", "status": "error"}, hostile, "")
    embed = body["embeds"][0]
    assert body["allowed_mentions"] == {"parse": []}
    assert embed["description"].count("```") == 2
    assert "](https://evil.example)" not in _field(embed, "Mods involved")
    assert "**boom**" not in body["content"]


def test_no_diagnosis_still_posts_a_useful_embed():
    body = alert_payload({"id": "s", "name": "A", "status": "failed"}, None, "")
    embed = body["embeds"][0]
    assert "No cause found" in embed["description"]
    assert [f["name"] for f in embed["fields"]] == ["Status", "Went down", "Failed starts"]
    assert "url" not in embed


def test_embed_stays_within_discord_limits():
    many = dict(DIAGNOSIS, culprits=[dict(DIAGNOSIS["culprits"][0], mod_id=f"M{i}", name="N" * 80) for i in range(30)])
    embed = alert_payload({"id": "s", "name": "x" * 400, "status": "error"}, many, "")["embeds"][0]
    assert len(embed["title"]) <= 256 and len(embed["description"]) <= 4096
    assert all(len(f["value"]) <= 1024 for f in embed["fields"])
    assert "more on the Diagnosis tab" in _field(embed, "Mods involved")


def test_sample_payload_is_marked_as_a_test():
    from services.webhook_alerts import sample_payload

    body = sample_payload()
    assert body["event"] == "test" and "Test alert" in body["content"]
    assert "Example Medical Mod" in _field(body["embeds"][0], "Mods involved")
