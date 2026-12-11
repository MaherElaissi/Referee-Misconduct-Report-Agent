"""Turns recorded activity and the configuration into "what is wrong and how to fix it"."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from pydantic import SecretStr, ValidationError

from .activity import ActivityStore, Status
from .connections import Result, last_result, services
from .leagues import load_leagues
from .settings import PROJECT_ROOT, Settings

HEARTBEAT_SECONDS = 15
HEARTBEAT_STALE = timedelta(seconds=60)
RECENT_LOG = timedelta(minutes=2)  # polling errors older than this have recovered


class Severity(StrEnum):
    BLOCKING = "blocking"  # sheets cannot be read, or reports cannot be sent, until this is fixed
    WARNING = "warning"


@dataclass(frozen=True)
class Problem:
    title: str
    fix: str
    reply: str = ""  # what the bot tells the referee, when it differs from the general message


@dataclass(frozen=True)
class Issue:
    problem: Problem
    severity: Severity
    detail: str = ""


PROBLEMS: dict[str, Problem] = {
    # reading with Gemini
    "gemini_busy": Problem(
        "Every Gemini model is overloaded or too slow",
        "The main model and the fallbacks all failed. Wait a few minutes and send the sheet again. If it lasts more "
        "than a day, add other models to GEMINI_FALLBACK_MODELS in .env and restart the bot.",
        "Gemini is busy right now, so I couldn't read the sheet. It is saved; send it again in a few minutes.",
    ),
    "gemini_quota": Problem(
        "The Gemini usage limit is reached",
        "In Google AI Studio, check that billing is on and that the spending limit is not used up.",
    ),
    "gemini_key": Problem(
        "Gemini rejected the API key",
        "Copy the key again from Google AI Studio into GEMINI_API_KEY in .env, then restart the bot.",
    ),
    "gemini_model": Problem(
        "The Gemini model does not exist",
        "Set GEMINI_MODEL=gemini-3.8-flash in .env, then restart the bot.",
    ),
    "gemini_error": Problem(
        "Gemini refused the request",
        "Send the sheet again. If it repeats, the code needs a fix: give Claude the detail shown here.",
    ),
    "network": Problem(
        "The bot could not reach Gemini",
        "Check this computer's internet connection, then send the sheet again.",
    ),
    "incomplete": Problem(
        "Gemini stopped before finishing its answer",
        "Send the sheet again. If it repeats with the same sheet, give Claude the detail shown here.",
    ),
    "bad_answer": Problem(
        "Gemini's answer did not have the expected form",
        "Send the sheet again. If it repeats, the code needs a fix: give Claude the detail shown here.",
    ),
    # the file
    "unsupported_file": Problem("The file is not a photo or PDF", "Send a JPEG, PNG, HEIC, WebP or PDF."),
    "too_big": Problem("The file is over 20 MB", "Send a smaller file. Telegram bots cannot download more than 20 MB."),
    # the bot
    "telegram_network": Problem(
        "Telegram could not be reached",
        "Check this computer's internet connection. The bot reconnects by itself; then send the sheet again.",
    ),
    "interrupted": Problem(
        "The bot was stopped while working on the sheet",
        "Send the sheet again, and keep the bot window open until it replies.",
    ),
    "bug": Problem(
        "The bot hit an unexpected error",
        "The code needs a fix: give Claude the error from the log below.",
        "Something went wrong on my side, so I couldn't finish with this sheet.",
    ),
    "bot_stopped": Problem(
        "The bot is not running",
        "Double-click Referee Report Bot on the desktop and keep its window open.",
    ),
    "telegram_token": Problem(
        "Telegram rejected the bot token",
        "Copy the token again from @BotFather into TELEGRAM_BOT_TOKEN in .env, then start the bot.",
    ),
    "two_copies": Problem(
        "Two copies of the bot are running",
        "Close all the bot windows, then start it once.",
    ),
    "restart_needed": Problem(
        "The settings or code changed after the bot started",
        "Close the bot window and start it again to use the changes.",
    ),
    "low_resolution": Problem(
        "The last sheet was a low-resolution image",
        "Send it as a file (📎 → File), not as a photo. Small images make IDs and jersey numbers easy to misread.",
    ),
    # configuration
    "bad_env": Problem("A value in .env is not valid", "Correct the setting named here, then restart the bot."),
    "no_token": Problem("No Telegram token", "Put the token from @BotFather in TELEGRAM_BOT_TOKEN in .env."),
    "no_users": Problem(
        "Nobody is allowed to use the bot",
        "Put your Telegram ID, from @userinfobot, in ALLOWED_TELEGRAM_USER_IDS in .env.",
    ),
    "no_gemini_key": Problem(
        "No Gemini key, so sheets are saved but not read",
        "Put a key from Google AI Studio in GEMINI_API_KEY in .env, then restart the bot.",
    ),
    "leagues": Problem(
        "The league settings are not usable",
        "Correct config/leagues.yaml, then run: python scripts/check_config.py",
    ),
    "test_mode": Problem(
        "Test mode: reports go to your test address, not to the leagues",
        "This is fine while testing. Before a real report, delete the test_recipient line in config/leagues.yaml "
        "and restart the bot.",
    ),
    # email
    "no_gmail": Problem(
        "Gmail is not connected, so the bot cannot email reports",
        "Follow docs/gmail-setup.md once. Until then the bot gives you the PDF to send yourself.",
    ),
    "gmail_signin": Problem(
        "The Gmail sign-in is missing or has expired",
        "Double-click scripts\\connect_gmail.cmd in the project folder and sign in, then tap Send again. If it expires "
        "every 7 days, see docs/gmail-setup.md.",
        "I couldn't email the report: the Gmail sign-in has expired or is missing. Sign in again (the dashboard says "
        "how), then tap Send again. Your report is saved.",
    ),
    "gmail_api_off": Problem(
        "The Gmail API is turned off for your Google app",
        "Turn it on at https://console.cloud.google.com/apis/enableflow;apiid=gmail.googleapis.com (same project "
        "as credentials.json). The dashboard checks again within a few minutes.",
        "I couldn't email the report: the Gmail API is turned off. The dashboard says how to fix it.",
    ),
    "gmail_network": Problem(
        "The bot could not reach Gmail",
        "Check this computer's internet connection, then tap Send again.",
        "I couldn't reach Gmail, so the report was not emailed. Tap Send again in a moment.",
    ),
    "gmail_error": Problem(
        "Gmail refused the email",
        "Tap Send again. If it repeats, check that the Gmail API is enabled (docs/gmail-setup.md, step 2).",
        "Gmail refused the email, so the report was not sent. The dashboard says what to check.",
    ),
    "mail_unsure": Problem(
        "It is not certain that the last report was emailed",
        "Look in your Gmail Sent folder. Only tap Send again if the report is not there.",
        "⚠️ The connection dropped while sending, so I don't know if the email went out. Look in your Gmail Sent "
        "folder, and only tap Send again if it is not there.",
    ),
    "form_missing": Problem("A league's report form is missing", "Put the form PDF named here in the forms folder."),
}

FILE_PROBLEMS = {"unsupported_file", "too_big"}  # about one file, so they say nothing about the bot
DEFAULT_REPLY = "I couldn't read the sheet this time. It is saved; send it again to retry."


def reply_for(code: str) -> str:
    return PROBLEMS[code].reply or DEFAULT_REPLY


def bot_running(store: ActivityStore, at: datetime | None = None) -> bool:
    beat = store.state("heartbeat")
    return bool(beat) and (at or datetime.now(UTC)) - datetime.fromisoformat(beat) < HEARTBEAT_STALE


def open_issues(store: ActivityStore, settings: Settings | ValidationError, at: datetime | None = None) -> list[Issue]:
    """Everything that needs attention now, blocking issues first. A reading problem closes once a sheet is read."""
    at = at or datetime.now(UTC)
    issues = [
        *_bot_issues(store, at),
        *_config_issues(settings),
        *_sheet_issues(store),
        *_connection_issues(store, settings),
    ]
    return sorted(issues, key=lambda issue: issue.severity is not Severity.BLOCKING)


def _blocking(code: str, detail: str = "") -> Issue:
    return Issue(PROBLEMS[code], Severity.BLOCKING, detail)


def _warning(code: str, detail: str = "") -> Issue:
    return Issue(PROBLEMS[code], Severity.WARNING, detail)


def _bot_issues(store: ActivityStore, at: datetime) -> Iterator[Issue]:
    logs = store.logs(20)
    if not bot_running(store, at):
        rejected = any("InvalidToken" in line["message"] for line in logs[:5])
        yield _blocking("telegram_token" if rejected else "bot_stopped")
        return
    recent = " ".join(line["message"] for line in logs if at - datetime.fromisoformat(line["at"]) < RECENT_LOG)
    if "telegram.error.Conflict" in recent:
        yield _blocking("two_copies")
    elif "telegram.error.NetworkError" in recent or "telegram.error.TimedOut" in recent:
        yield _blocking("telegram_network")
    started = store.state("started")
    if started and _last_change() > datetime.fromisoformat(started):
        yield _warning("restart_needed")


def _last_change() -> datetime:
    files = [PROJECT_ROOT / ".env", *Path(__file__).parent.glob("*.py")]
    return datetime.fromtimestamp(max(f.stat().st_mtime for f in files if f.exists()), UTC)


def _config_issues(settings: Settings | ValidationError) -> Iterator[Issue]:
    if isinstance(settings, ValidationError):
        # names only: the error itself quotes the value, which may be a secret
        names = {str(error["loc"][0]).upper() for error in settings.errors(include_input=False) if error["loc"]}
        yield _blocking("bad_env", ", ".join(sorted(names)))
        return
    if not _is_set(settings.telegram_bot_token):
        yield _blocking("no_token")
    if not settings.allowed_telegram_user_ids:
        yield _blocking("no_users")
    if not _is_set(settings.gemini_api_key):
        yield _blocking("no_gemini_key")
    if not settings.gmail_token_file.exists():
        yield _warning("no_gmail")
    try:
        config = load_leagues(settings.leagues_file)
    except FileNotFoundError:
        yield _warning("leagues", "config/leagues.yaml does not exist")
        return
    except Exception as e:
        yield _warning("leagues", type(e).__name__)
        return
    if config.test_recipient:
        yield _warning("test_mode")
    missing = {config.form_path(key, settings.forms_dir).name for key in config.leagues}
    missing = sorted(name for name in missing if not (settings.forms_dir / name).exists())
    if missing:
        yield _warning("form_missing", ", ".join(missing))


NOT_SET_UP = {"no_gmail", "no_token", "no_gemini_key"}  # reported once, by _config_issues


def gmail_check(store: ActivityStore) -> Result | None:
    return last_result(store, "gmail")


def _connection_issues(store: ActivityStore, settings: Settings | ValidationError) -> Iterator[Issue]:
    """Failed connection checks, and the last attempt to email a report until one succeeds."""
    gmail = gmail_check(store)
    if isinstance(settings, Settings):
        failed: dict[str, list] = {}  # one issue per problem, naming every service that has it
        for service in services(settings):
            result = last_result(store, service.key)
            if result is None or result.ok or result.result in NOT_SET_UP:
                continue
            failed.setdefault(result.result if result.result in PROBLEMS else "bug", []).append((service, result))
        for code, entries in failed.items():
            names = ", ".join(service.label for service, _ in entries)
            details = " ".join(dict.fromkeys(result.detail for _, result in entries if result.detail))
            checked = f"{names}: checked {entries[0][1].at.astimezone():%H:%M}. {details}".strip()
            backups_only = all(service.backup for service, _ in entries)
            yield (_warning if backups_only else _blocking)(code, checked)
    code = store.state("mail_problem")
    if code in PROBLEMS and not (gmail and code == gmail.result):
        yield _blocking(code)


def _is_set(secret: SecretStr | None) -> bool:
    return secret is not None and bool(secret.get_secret_value())


def _sheet_issues(store: ActivityStore) -> Iterator[Issue]:
    finished = [s for s in store.submissions() if s["finished_at"] and s["problem"] not in FILE_PROBLEMS]
    if not finished:
        return
    failures = 0
    for sheet in finished:
        if sheet["status"] != Status.FAILED:
            break
        failures += 1
    if failures:
        code = finished[0]["problem"] if finished[0]["problem"] in PROBLEMS else "bug"
        count = "The last sheet failed" if failures == 1 else f"The last {failures} sheets failed"
        detail = finished[0]["detail"]
        yield _blocking(code, f"{count}: {detail}" if detail else f"{count}.")
    if finished[0]["low_resolution"]:
        yield _warning("low_resolution", f"{finished[0]['width']} × {finished[0]['height']} pixels")
