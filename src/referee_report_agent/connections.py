"""Check that the bot can reach each outside service, without sending a message, reading a sheet or spending money.

- Telegram: asks who the bot is (getMe). It does not fetch messages, so it does not disturb the running bot.
- Gemini: looks up each configured model. Looking up is free and sends no data.
- Gmail: see `GmailSender.check`.

Each result is a key of `diagnosis.PROBLEMS`, or "connected". Details never contain a secret: only names of errors.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

import httpx
from google import genai
from google.genai import errors, types

from .activity import ActivityStore, now
from .extraction import NETWORK_ERRORS, TIMEOUTS, _api_problem
from .mailer import GmailSender
from .settings import Settings

CONNECTED = "connected"
TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class Service:
    key: str  # where its last result is kept, e.g. "gemini:gemini-3.8-flash"
    label: str
    check: Callable[[], tuple[str, str]]  # (result, detail)
    backup: bool = False  # a fallback model: a problem is worth fixing, but does not stop the bot


@dataclass(frozen=True)
class Result:
    result: str
    at: datetime
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.result == CONNECTED


def services(settings: Settings) -> list[Service]:
    """Everything the bot needs, in the order it is used."""
    models = [settings.gemini_model, *(m for m in settings.gemini_fallback_models if m != settings.gemini_model)]
    return [
        Service("telegram", "Telegram", lambda: check_telegram(settings)),
        *(
            Service(
                f"gemini:{model}",
                f"Gemini, {'main model' if i == 0 else 'backup'} {model}",
                lambda model=model: check_gemini(settings, model),
                backup=i > 0,
            )
            for i, model in enumerate(dict.fromkeys(models))
        ),
        Service("gmail", "Gmail", lambda: check_gmail(settings)),
    ]


def state_key(service: str) -> str:
    return f"check:{service}"


def last_result(store: ActivityStore, service: str) -> Result | None:
    value = store.state(state_key(service))
    if not value:
        return None
    head, _, detail = value.partition("\t")
    result, _, at = head.partition(" ")
    return Result(result, datetime.fromisoformat(at), detail)


def record(store: ActivityStore, service: str, result: str, detail: str = "") -> None:
    store.set_state(state_key(service), f"{result} {now()}\t{detail}")


def check_all(store: ActivityStore, settings: Settings) -> None:
    """Check every service at the same time and record the results."""
    targets = services(settings)

    def run(service: Service) -> tuple[str, str]:
        try:
            return service.check()
        except Exception as e:  # a check must never take the dashboard down
            return "check_failed", type(e).__name__

    with ThreadPoolExecutor(len(targets)) as pool:
        outcomes = list(pool.map(run, targets))
    for service, (result, detail) in zip(targets, outcomes, strict=True):
        record(store, service.key, result, detail)


# --- the checks ---


def check_telegram(settings: Settings) -> tuple[str, str]:
    token = settings.telegram_bot_token.get_secret_value() if settings.telegram_bot_token else ""
    if not token:
        return "no_token", ""
    try:
        # The token is part of the address, so neither the address nor the error text is ever shown or logged.
        response = httpx.get(f"https://api.telegram.org/bot{token}/getMe", timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as e:
        return "telegram_network", type(e).__name__
    if response.status_code in (401, 404):
        return "telegram_token", f"Telegram answered {response.status_code}"
    try:
        username = response.json()["result"]["username"]
    except (ValueError, KeyError, TypeError):
        return "telegram_network", f"Telegram answered {response.status_code}"
    return CONNECTED, f"@{username}"


def check_gemini(settings: Settings, model: str) -> tuple[str, str]:
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
    if not key:
        return "no_gemini_key", ""
    options = types.HttpOptions(timeout=TIMEOUT_SECONDS * 1000, retry_options=types.HttpRetryOptions(attempts=1))
    try:
        client = genai.Client(api_key=key, http_options=options)  # held: a client nobody holds is closed early
        try:
            client.models.get(model=model)
        finally:
            client.close()
    except errors.APIError as e:
        return _api_problem(e), f"Gemini answered {e.code} {e.status}"
    except NETWORK_ERRORS as e:
        return ("gemini_busy" if isinstance(e, TIMEOUTS) else "network"), type(e).__name__
    return CONNECTED, ""


def check_gmail(settings: Settings) -> tuple[str, str]:
    return GmailSender(settings.gmail_token_file).check(), ""
