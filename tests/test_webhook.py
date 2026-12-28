from __future__ import annotations

from dataclasses import replace

from conftest import TEST_SECRET
from csbot.engine import build_engine
from csbot.webhook import UpdateDeduplicator, create_app


def payload(update_id: int, text: str = "/start", *, user_id: int = 42, first_name: str = "Ali", username: str | None = "ali"):
    message = {
        "message_id": update_id,
        "date": 1700000000,
        "chat": {"id": user_id, "type": "private"},
        "from": {"id": user_id, "is_bot": False, "first_name": first_name},
        "text": text,
    }
    if username is not None:
        message["from"]["username"] = username
    return {"update_id": update_id, "message": message}


def make_client(engine, settings, test_logger):
    app = create_app(settings, engine=engine, logger=test_logger)
    app.config.update(TESTING=True)
    return app.test_client()


def post(client, body, secret=TEST_SECRET, path="/webhook"):
    headers = {}
    if secret is not None:
        headers["X-Telegram-Bot-Api-Secret-Token"] = secret
    return client.post(path, json=body, headers=headers)


def test_health_endpoints(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    for path in ["/health", "/api/health", "/"]:
        response = client.get(path)
        assert response.status_code == 200
        assert response.get_json() == {"status": "ok"}
    assert fake_telegram.calls == []


def test_webhook_rejects_missing_or_wrong_secret(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    body = payload(1)
    assert post(client, body, secret=None).status_code == 401
    assert post(client, body, secret="wrong-secret").status_code == 401
    assert post(client, body, secret="wrong-secret", path="/").status_code == 401
    assert post(client, body, secret="wrong-secret", path="/api/index").status_code == 401
    assert fake_telegram.calls == []


def test_webhook_processes_valid_update(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    response = post(client, payload(1, "/start"))
    assert response.status_code == 200
    assert response.get_json() == {"ok": True}
    assert len(fake_telegram.replies) == 1
    assert len(fake_telegram.membership_calls) == 4


def test_webhook_accepts_all_entry_paths(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    for index, path in enumerate(["/", "/webhook", "/api/webhook", "/api/index"], start=1):
        response = post(client, payload(index, "/about"), path=path)
        assert response.status_code == 200, path
    assert len(fake_telegram.replies) == 4


def test_webhook_deduplicates_retried_update(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    body = payload(7, "/start")
    first = post(client, body)
    second = post(client, body)
    assert first.status_code == 200 and first.get_json() == {"ok": True}
    assert second.status_code == 200 and second.get_json() == {"ok": True, "duplicate": True}
    assert len(fake_telegram.replies) == 1
    assert len(fake_telegram.membership_calls) == 4


def test_webhook_rejects_invalid_json_and_shape(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    headers = {"X-Telegram-Bot-Api-Secret-Token": TEST_SECRET}
    assert client.post("/webhook", data="not json", content_type="application/json", headers=headers).status_code == 400
    assert post(client, ["not", "an", "object"]).status_code == 400
    assert post(client, {"message": {}}).status_code == 400
    assert post(client, {"update_id": "abc"}).status_code == 400
    assert post(client, {"update_id": True}).status_code == 400
    response = client.post("/webhook", data="{bad", content_type="application/json", headers=headers)
    assert response.status_code == 400
    assert fake_telegram.calls == []


def test_webhook_invalid_update_releases_dedupe(engine, settings, test_logger, fake_telegram):
    client = make_client(engine, settings, test_logger)
    invalid = {"update_id": 9, "message": "not-an-object"}
    response = post(client, invalid)
    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_update"
    # Same update_id with valid payload must still be processed (reservation released).
    good = post(client, payload(9, "/about"))
    assert good.status_code == 200
    assert len(fake_telegram.replies) == 1


def test_webhook_processing_failure_returns_500_and_allows_retry(engine, settings, test_logger):
    class FailingEngine:
        def __init__(self):
            self.bot = engine.bot
            self.settings = engine.settings
            self.calls = 0
            self.should_fail = True

        def process_update(self, update):
            self.calls += 1
            if self.should_fail:
                raise RuntimeError("boom")

    failing = FailingEngine()
    client = make_client(failing, settings, test_logger)
    body = payload(11, "/about")
    first = post(client, body)
    assert first.status_code == 500
    assert failing.calls == 1
    failing.should_fail = False
    second = post(client, body)
    assert second.status_code == 200
    assert failing.calls == 2


def test_webhook_missing_secret_config_returns_500(engine, settings, test_logger):
    bad_settings = replace(settings, webhook_secret="")
    client = make_client(engine, bad_settings, test_logger)
    assert client.get("/health").status_code == 200
    response = post(client, payload(1, "/start"))
    assert response.status_code == 500
    assert response.get_json()["error"] == "server_misconfigured"


def test_create_app_lazily_loads_settings_and_engine(settings, test_logger, fake_telegram):
    calls = []

    def load():
        calls.append("settings")
        return settings

    def factory(effective_settings, **kwargs):
        calls.append(("engine", kwargs.get("threaded")))
        built = build_engine(effective_settings, threaded=False, logger=test_logger, sleep=lambda s: None)
        fake_telegram.attach(built.bot)
        return built

    lazy_app = create_app(
        None,
        load_settings_fn=load,
        engine_factory=factory,
        logger=test_logger,
    )
    lazy_app.config.update(TESTING=True)
    client = lazy_app.test_client()

    # Health checks never initialize settings or the engine.
    assert client.get("/health").status_code == 200
    assert calls == []

    # Unauthorized requests need settings only to validate the secret; no engine.
    assert post(client, payload(1), secret="bad").status_code == 401
    assert calls == ["settings"]

    response = post(client, payload(2, "/about"))
    assert response.status_code == 200
    assert calls == ["settings", ("engine", False)]
    assert len(fake_telegram.replies) == 1


def test_deduplicator_ttl_and_capacity():
    now = [0.0]
    dedup = UpdateDeduplicator(ttl_seconds=10, max_size=2, clock=lambda: now[0])
    assert dedup.reserve(1) is True
    assert dedup.reserve(1) is False
    dedup.release(1)
    assert dedup.reserve(1) is True
    assert dedup.reserve(2) is True
    assert dedup.reserve(3) is True  # evicts 1
    assert dedup.reserve(1) is True
    now[0] = 100.0
    assert dedup.reserve(3) is True  # expired
