"""Connection checks, with every service replaced. Nothing leaves this machine."""

import httpx
import pytest
from google.genai import errors

from referee_report_agent import connections
from referee_report_agent.activity import ActivityStore
from referee_report_agent.settings import Settings

TOKEN = "123456:secret-token-value"


def settings(**values) -> Settings:
    base = {"telegram_bot_token": TOKEN, "gemini_api_key": "gemini-secret", "gemini_fallback_models": "backup-model"}
    return Settings(_env_file=None, **{**base, **values})


@pytest.mark.parametrize(
    ("answer", "result", "detail"),
    [
        (httpx.Response(200, json={"ok": True, "result": {"username": "ref_bot"}}), "connected", "@ref_bot"),
        (httpx.Response(401, json={"ok": False}), "telegram_token", "Telegram answered 401"),
        (httpx.ConnectError("offline"), "telegram_network", "ConnectError"),
    ],
)
def test_telegram(monkeypatch, answer, result, detail):
    def get(url, timeout):
        assert url.endswith("/getMe")  # asks who the bot is; fetches no messages
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx, "get", get)
    assert connections.check_telegram(settings()) == (result, detail)
    assert TOKEN not in detail


def test_telegram_without_a_token():
    assert connections.check_telegram(settings(telegram_bot_token=None)) == ("no_token", "")


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (None, "connected"),
        (
            errors.ClientError(400, {"error": {"message": "API key not valid", "status": "INVALID_ARGUMENT"}}),
            "gemini_key",
        ),
        (errors.ClientError(404, {"error": {"message": "not found", "status": "NOT_FOUND"}}), "gemini_model"),
        (httpx.ConnectError("offline"), "network"),
    ],
)
def test_gemini_looks_up_the_model(monkeypatch, error, result):
    looked_up = []

    class Models:
        def get(self, model):
            looked_up.append(model)
            if error:
                raise error

    closed = []
    client = type("C", (), {"models": Models(), "close": lambda self: closed.append(True)})()
    monkeypatch.setattr(connections.genai, "Client", lambda **kw: client)
    assert connections.check_gemini(settings(), "some-model")[0] == result
    assert looked_up == ["some-model"] and closed


def test_check_all_records_every_service_and_survives_a_crash(tmp_path, monkeypatch):
    store = ActivityStore(tmp_path / "a.db")
    monkeypatch.setattr(connections, "check_telegram", lambda s: ("connected", "@ref_bot"))
    monkeypatch.setattr(connections, "check_gemini", lambda s, model: ("connected", ""))

    def broken(s):
        raise RuntimeError("boom")

    monkeypatch.setattr(connections, "check_gmail", broken)
    connections.check_all(store, settings())
    keys = [service.key for service in connections.services(settings())]
    assert keys == ["telegram", "gemini:gemini-3.8-flash", "gemini:backup-model", "gmail"]
    assert connections.last_result(store, "telegram").detail == "@ref_bot"
    assert connections.last_result(store, "gmail").result == "check_failed"
    assert [s.backup for s in connections.services(settings())] == [False, False, True, False]
