"""Telegram channel: allow-list, commands, and receiving the gamesheet (tasks T15, T16).

The questions that follow are in `report_chat`.

Runs with long polling for the MVP (`python -m referee_report_agent`); webhook mode comes with deployment (T38).
"""

import asyncio
import contextlib
import logging
import sqlite3
import traceback
from datetime import UTC, datetime
from pathlib import Path

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from .activity import ActivityLogHandler, ActivityStore, RedactingFormatter, Status, now
from .conversation import DraftStore, Interview
from .diagnosis import HEARTBEAT_SECONDS, reply_for
from .extraction import ExtractionError, GeminiReader
from .laws import SEND_OFF_LABELS
from .leagues import load_leagues
from .mailer import GmailSender
from .models import Gamesheet, Reading
from .preprocessing import PreparedImage, UnsupportedFile, prepare
from .report_chat import BUTTON_PREFIX, ReportChat
from .settings import Settings

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024  # Telegram bots cannot download files larger than this

HELP = (
    "Send me the gamesheet <b>as a file</b> (📎 → File), not as a photo, so Telegram does not compress it.\n"
    "A PDF scan works too.\n\n"
    "/new – start a new report\n"
    "/cancel – drop the current report\n"
    "/help – this message\n\n"
    "I read it, ask about anything missing, and show you the finished report. "
    "Nothing is emailed until you tap <b>Send</b> under that preview."
)
RESEND_AS_FILE = (
    "⚠️ Telegram compressed this photo, which makes IDs and jersey numbers harder to read. "
    "If you can, send it again as a file: 📎 → File."
)


# --- access control ---


def allow_list_gate(allowed: set[int]):
    """Handler that runs before all others and silently drops updates from anyone not allow-listed."""

    async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if user is None or user.id not in allowed:
            log.warning("ignored update from user %s", user.id if user else "unknown")
            raise ApplicationHandlerStop

    return gate


# --- commands ---


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Hi! I turn a gamesheet into a misconduct report.\n\n" + HELP, parse_mode=ParseMode.HTML
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(HELP, parse_mode=ParseMode.HTML)


def new_report(chat: ReportChat | None):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if chat:
            chat.drop(update.effective_user.id)
        await update.effective_message.reply_text("New report. Send me the gamesheet as a file.")

    return handler


def cancel(chat: ReportChat | None):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        dropped = chat is not None and chat.drop(update.effective_user.id)
        await update.effective_message.reply_text(
            "Report dropped. Nothing was sent." if dropped else "There is no report in progress."
        )

    return handler


def other_message(chat: ReportChat | None):
    """Typed answers, and anything the bot has no use for."""

    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if message is None:
            return
        is_answer = message.text and not message.text.startswith("/")
        if chat and is_answer and await chat.on_text(update, context):
            return
        await message.reply_text("Send me the gamesheet as a file, or /help.")

    return handler


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log where it failed and tell the referee. The error's own text may quote a report, so it is left out."""
    error = context.error
    if isinstance(error, TelegramError):
        log.error("telegram.error.%s: %s", type(error).__name__, error)
        return
    where = "".join(traceback.format_tb(error.__traceback__))
    log.error("unexpected %s\n%s", type(error).__name__, where)
    if isinstance(update, Update) and update.effective_message:
        with contextlib.suppress(TelegramError):
            await update.effective_message.reply_text(reply_for("bug"))


# --- receiving the gamesheet ---


def receive_sheet(
    uploads_dir: Path, activity: ActivityStore, reader: GeminiReader | None = None, chat: ReportChat | None = None
):
    """Save the sheet, then have `reader` read it. Without a reader (no Gemini key) it is only saved.

    Each step is recorded in `activity`, whatever the outcome, so the dashboard can show what happened.
    """

    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if chat and chat.in_progress(update.effective_user.id):
            await message.reply_text(
                "You have a report in progress. Finish it, or send /cancel to drop it, then send the new sheet."
            )
            await chat.ask_again(message, update.effective_user.id)
            return
        compressed = not message.document
        attachment = message.photo[-1] if compressed else message.document  # last = largest size Telegram kept
        filename = "photo.jpg" if compressed else message.document.file_name or "sheet"
        sheet_id = activity.add_submission(
            user_id=update.effective_user.id,
            file_type=file_suffix(filename),
            size_bytes=attachment.file_size,
            compressed=compressed,
        )
        try:
            await process(update, context, sheet_id, attachment, filename, compressed)
        except TelegramError as e:
            activity.update(sheet_id, status=Status.FAILED, problem="telegram_network", detail=type(e).__name__)
            raise
        except Exception as e:
            activity.update(sheet_id, status=Status.FAILED, problem="bug", detail=type(e).__name__)
            raise  # on_error logs it and tells the referee

    async def process(update, context, sheet_id: int, attachment, filename: str, compressed: bool) -> None:
        message = update.effective_message
        if attachment.file_size and attachment.file_size > MAX_FILE_BYTES:
            activity.update(sheet_id, status=Status.REFUSED, problem="too_big")
            await message.reply_text(
                "That file is over 20 MB, which Telegram bots cannot download. Send a smaller one."
            )
            return

        await message.chat.send_action(ChatAction.TYPING)
        telegram_file = await attachment.get_file()
        data = bytes(await telegram_file.download_as_bytearray())

        try:
            pages = await asyncio.to_thread(prepare, data)
        except UnsupportedFile:
            activity.update(sheet_id, status=Status.REFUSED, problem="unsupported_file")
            await message.reply_text("I can't read that file. Send a photo (JPEG, HEIC, PNG…) or a PDF scan.")
            return

        save_original(uploads_dir, update.effective_user.id, filename, data)
        activity.update(
            sheet_id,
            status=Status.READING if reader else Status.SAVED,
            problem=None if reader else "no_gemini_key",
            pages=len(pages),
            width=pages[0].width,
            height=pages[0].height,
            low_resolution=any(page.low_resolution for page in pages),
        )
        await message.reply_text(summary(pages, compressed, will_read=reader is not None))
        if reader is None:
            return

        await message.chat.send_action(ChatAction.TYPING)
        try:
            extraction = await reader.read(pages)
        except ExtractionError as e:
            log.warning("sheet %d: extraction failed: %s", sheet_id, e)
            activity.update(sheet_id, status=Status.FAILED, problem=e.problem, detail=str(e))
            await message.reply_text(reply_for(e.problem))
            return
        sheet, usage = extraction.gamesheet, extraction.usage
        await message.reply_text(describe(sheet, fallback_model=usage.model if extraction.fallback else None))
        activity.update(
            sheet_id,
            status=Status.READ,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=usage.cost_usd,
            players=len(sheet.players),
            cautions=len(sheet.cautions),
            send_offs=len(sheet.send_offs),
            doubtful=sheet.doubtful(),
        )
        if chat:
            await chat.begin(message, update.effective_user.id, sheet, sheet_id)
        else:
            await message.reply_text("I can't continue: the league settings are not usable. See the dashboard.")

    return handler


def file_suffix(filename: str) -> str:
    return Path(filename).suffix.lower()[:8] or ".bin"


def save_original(uploads_dir: Path, user_id: int, filename: str, data: bytes) -> Path:
    """Keep the file exactly as received, for the audit trail (T35). The folder is gitignored."""
    uploads_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = uploads_dir / f"{stamp}_{user_id}{file_suffix(filename)}"
    path.write_bytes(data)
    return path


def summary(pages: list[PreparedImage], compressed: bool, *, will_read: bool) -> str:
    count = f"{len(pages)} pages" if len(pages) > 1 else "1 page"
    lines = [f"✅ Got the gamesheet ({count})."]
    if compressed or any(page.low_resolution for page in pages):
        lines.append(RESEND_AS_FILE)
    if will_read:
        lines.append("Reading it now, this can take a few minutes when Gemini is busy…")
    else:
        lines.append("I've saved it, but I can't read it: GEMINI_API_KEY is not set in .env.")
    return "\n\n".join(lines)


def describe(sheet: Gamesheet, fallback_model: str | None = None) -> str:
    """What the AI read, as plain text. "❓" marks anything the referee will have to confirm."""
    match = sheet.match
    lines = [
        f"Game: {_show(match.game_number)} on {_show(match.date)}",
        f"Teams: {_show(match.home_team)} (home) vs {_show(match.away_team)} (away)",
        f"Players: {len(sheet.players)}, cautions: {len(sheet.cautions)}, send-offs: {len(sheet.send_offs)}",
    ]
    for send_off in sheet.send_offs:
        player = send_off.player
        reason = send_off.reason.model_copy(update={"value": SEND_OFF_LABELS.get(send_off.reason.value)})
        lines.append(
            f"🟥 {player.team.value} #{_show(player.jersey_number)} {_show(player.name)}, "
            f"ID {_show(player.registration_id)}, minute {_show(send_off.minute)}, reason: {_show(reason)}"
        )
    if not sheet.send_offs:
        lines.append("I found no send-off on this sheet.")
    if fallback_model:
        lines.append(f"⚠️ The main AI model was busy, so {fallback_model} read this. Check it extra carefully.")
    lines.append("❓ = not sure or not on the sheet. Please check everything against the sheet.")
    return "\n".join(lines)


def _show(reading: Reading) -> str:
    if reading.value is None:
        return "❓"
    return f"{reading.value} ❓" if reading.needs_referee else str(reading.value)


# --- wiring ---


def heartbeat(activity: ActivityStore):
    """Start/stop hooks that keep telling the dashboard the bot is alive."""
    task: asyncio.Task | None = None

    async def beat() -> None:
        while True:
            try:
                activity.set_state("heartbeat", now())
            except sqlite3.Error as e:
                log.warning("could not write the heartbeat: %s", e)
            await asyncio.sleep(HEARTBEAT_SECONDS)

    async def start_beating(app: Application) -> None:
        nonlocal task
        activity.mark_interrupted()
        activity.set_state("started", now())
        task = asyncio.create_task(beat())

    async def stop_beating(app: Application) -> None:
        if task:
            task.cancel()
        activity.set_state("heartbeat", datetime.min.replace(tzinfo=UTC).isoformat())

    return start_beating, stop_beating


def report_chat(settings: Settings, activity: ActivityStore) -> ReportChat | None:
    """None when leagues.yaml is missing or wrong; the dashboard explains that one."""
    try:
        config = load_leagues(settings.leagues_file)
    except Exception as e:
        log.error("league settings not usable: %s", type(e).__name__)
        return None
    drafts = DraftStore(settings.data_dir / "drafts")
    mailer = GmailSender(settings.gmail_token_file)
    interview = Interview(config, can_email=lambda: mailer.connected)
    return ReportChat(interview, drafts, settings.forms_dir, activity, mailer)


def build_application(settings: Settings, activity: ActivityStore) -> Application:
    if settings.telegram_bot_token is None or not settings.telegram_bot_token.get_secret_value():
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set. Create the bot with @BotFather and put the token in .env.")
    if not settings.allowed_telegram_user_ids:
        raise SystemExit(
            "ALLOWED_TELEGRAM_USER_IDS is empty, so the bot would answer nobody. "
            "Put your Telegram user ID in .env (get it from @userinfobot)."
        )

    chat = report_chat(settings, activity)
    started, stopped = heartbeat(activity)
    token = settings.telegram_bot_token.get_secret_value()
    app = Application.builder().token(token).post_init(started).post_shutdown(stopped).build()
    app.add_handler(TypeHandler(Update, allow_list_gate(set(settings.allowed_telegram_user_ids))), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("new", new_report(chat)))
    app.add_handler(CommandHandler("cancel", cancel(chat)))
    reader = GeminiReader.from_settings(settings)
    if reader is None:
        log.warning("GEMINI_API_KEY is not set: gamesheets will be saved but not read")
    sheet_handler = receive_sheet(settings.data_dir / "uploads", activity, reader, chat)
    app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, sheet_handler))
    if chat:
        app.add_handler(CallbackQueryHandler(chat.on_button, pattern=f"^{BUTTON_PREFIX}"))
    app.add_handler(MessageHandler(filters.ALL, other_message(chat)))
    app.add_error_handler(on_error)
    return app


def run(settings: Settings) -> None:
    activity = ActivityStore(settings.data_dir / "activity.db")
    set_up_logging(settings, activity)
    try:
        build_application(settings, activity).run_polling(allowed_updates=Update.ALL_TYPES)
    except SystemExit as e:
        log.error("bot not started: %s", e)
        raise
    except InvalidToken as e:
        log.error("bot not started: InvalidToken, Telegram rejected the bot token")
        raise SystemExit("Telegram rejected TELEGRAM_BOT_TOKEN. Copy it again from @BotFather into .env.") from e
    except Exception:
        log.exception("bot crashed")
        raise SystemExit(1) from None


def set_up_logging(settings: Settings, activity: ActivityStore) -> None:
    secrets = [settings.telegram_bot_token, settings.gemini_api_key, settings.anthropic_api_key]
    secrets = [secret.get_secret_value() for secret in secrets if secret]
    console = logging.StreamHandler()
    console.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s", secrets))
    stored = ActivityLogHandler(activity)
    stored.setFormatter(RedactingFormatter("%(message)s", secrets))  # time and level have their own columns
    logging.basicConfig(level=logging.INFO, handlers=[console, stored])
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)  # request logs would print the bot token in URLs
