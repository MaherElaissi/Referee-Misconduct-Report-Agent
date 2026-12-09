from referee_report_agent.settings import Settings


def test_allowed_user_ids_from_comma_string(monkeypatch):
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_IDS", "123, 456")
    assert Settings(_env_file=None).allowed_telegram_user_ids == [123, 456]


def test_empty_allow_list_by_default(monkeypatch):
    monkeypatch.delenv("ALLOWED_TELEGRAM_USER_IDS", raising=False)
    assert Settings(_env_file=None).allowed_telegram_user_ids == []


def test_secrets_are_not_printed(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret")
    settings = Settings(_env_file=None)
    assert "super-secret" not in repr(settings)
    assert settings.gemini_api_key.get_secret_value() == "super-secret"
