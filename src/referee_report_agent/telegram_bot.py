"""Telegram channel: allow-list, commands, and receiving the gamesheet (tasks T15, T16).

Runs with long polling for the MVP (`python -m referee_report_agent`); webhook mode comes with deployment (T38).
"""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from .preprocessing import PreparedImage, UnsupportedFile, prepare
from .settings import Settings

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024  # Telegram bots cannot download files larger than this
SHEET_KEY = "sheet"  # context.user_data entry for the gamesheet being worked on

HELP = (
    "Send me the gamesheet <b>as a file</b> (📎 → File), not as a photo, so Telegram does not compress it.\n"
    "A PDF scan works too.\n\n"
    "/new – start a new report\n"
    "/cancel – drop the current report\n"
    "/help – this message\n\n"
    "Nothing is ever emailed until you tap <b>Send</b> on the final preview."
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


async def new_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop(SHEET_KEY, None)
    await update.effective_message.reply_text("New report. Send me the gamesheet as a file.")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    had_sheet = context.user_data.pop(SHEET_KEY, None) is not None
    await update.effective_message.reply_text(
        "Report dropped. Nothing was sent." if had_sheet else "There is no report in progress."
    )


# --- receiving the gamesheet ---


def receive_sheet(uploads_dir: Path):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if message.document:
            attachment, filename, compressed = message.document, message.document.file_name or "sheet", False
        else:
            attachment, filename, compressed = message.photo[-1], "photo.jpg", True  # largest size Telegram kept

        if attachment.file_size and attachment.file_size > MAX_FILE_BYTES:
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
            await message.reply_text("I can't read that file. Send a photo (JPEG, HEIC, PNG…) or a PDF scan.")
            return

        original = save_original(uploads_dir, update.effective_user.id, filename, data)
        context.user_data[SHEET_KEY] = {"original": str(original), "pages": len(pages)}
        await message.reply_text(summary(pages, compressed))

    return handler


def save_original(uploads_dir: Path, user_id: int, filename: str, data: bytes) -> Path:
    """Keep the file exactly as received, for the audit trail (T35). The folder is gitignored."""
    uploads_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = Path(filename).suffix.lower()[:8] or ".bin"
    path = uploads_dir / f"{stamp}_{user_id}{suffix}"
    path.write_bytes(data)
    return path


def summary(pages: list[PreparedImage], compressed: bool) -> str:
    count = f"{len(pages)} pages" if len(pages) > 1 else "1 page"
    lines = [f"✅ Got the gamesheet ({count})."]
    if compressed or any(page.low_resolution for page in pages):
        lines.append(RESEND_AS_FILE)
    lines.append("Reading the sheet is the next feature being built; for now I've saved it.")
    return "\n\n".join(lines)


async def unsupported_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("Send me the gamesheet as a file, or /help.")


# --- wiring ---


def build_application(settings: Settings) -> Application:
    if settings.telegram_bot_token is None or not settings.telegram_bot_token.get_secret_value():
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set. Create the bot with @BotFather and put the token in .env.")
    if not settings.allowed_telegram_user_ids:
        raise SystemExit(
            "ALLOWED_TELEGRAM_USER_IDS is empty, so the bot would answer nobody. "
            "Put your Telegram user ID in .env (get it from @userinfobot)."
        )

    app = Application.builder().token(settings.telegram_bot_token.get_secret_value()).build()
    app.add_handler(TypeHandler(Update, allow_list_gate(set(settings.allowed_telegram_user_ids))), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("new", new_report))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, receive_sheet(settings.data_dir / "uploads")))
    app.add_handler(MessageHandler(filters.ALL, unsupported_message))
    return app


def run(settings: Settings) -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request log would print the bot token in URLs
    build_application(settings).run_polling(allowed_updates=Update.ALL_TYPES)
