"""Bot handlers, driven with fake Telegram objects; nothing here talks to Telegram."""

import asyncio
import logging
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image
from telegram.ext import ApplicationHandlerStop, CommandHandler, MessageHandler, TypeHandler

from referee_report_agent import telegram_bot as bot
from referee_report_agent.activity import ActivityStore, Status
from referee_report_agent.diagnosis import bot_running
from referee_report_agent.extraction import Extraction, ExtractionError, Usage
from referee_report_agent.laws import SendOffReason
from referee_report_agent.models import Confidence, Gamesheet, Player, Reading, SendOff, Team
from referee_report_agent.settings import Settings

ALLOWED = 111


@pytest.fixture
def store(tmp_path_factory):
    return ActivityStore(tmp_path_factory.mktemp("activity") / "activity.db")


def jpeg(size=(3000, 2000)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, "white").save(out, "JPEG")
    return out.getvalue()


def fake_update(user_id=ALLOWED, *, document=None, photo=None):
    message = SimpleNamespace(
        document=document,
        photo=photo or [],
        reply_text=AsyncMock(),
        chat=SimpleNamespace(send_action=AsyncMock()),
    )
    return SimpleNamespace(effective_user=SimpleNamespace(id=user_id), effective_message=message)


def attachment(data: bytes, *, file_name=None, file_size=None):
    telegram_file = SimpleNamespace(download_as_bytearray=AsyncMock(return_value=bytearray(data)))
    return SimpleNamespace(
        file_name=file_name,
        file_size=len(data) if file_size is None else file_size,
        get_file=AsyncMock(return_value=telegram_file),
    )


def context():
    return SimpleNamespace(user_data={})


def replies(update) -> str:
    return "\n".join(call.args[0] for call in update.effective_message.reply_text.call_args_list)


# --- allow-list ---


def test_gate_lets_allowed_user_through():
    asyncio.run(bot.allow_list_gate({ALLOWED})(fake_update(ALLOWED), context()))


@pytest.mark.parametrize("user", [222, None])
def test_gate_stops_everyone_else(user):
    update = fake_update()
    update.effective_user = None if user is None else SimpleNamespace(id=user)
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(bot.allow_list_gate({ALLOWED})(update, context()))
    update.effective_message.reply_text.assert_not_called()  # ignored silently


# --- receiving the gamesheet ---


def test_document_is_saved_and_acknowledged(tmp_path, store):
    data = jpeg()
    update, ctx = fake_update(document=attachment(data, file_name="Sheet.JPG")), context()
    asyncio.run(bot.receive_sheet(tmp_path, store)(update, ctx))
    saved = list(tmp_path.iterdir())
    assert len(saved) == 1 and saved[0].suffix == ".jpg"
    assert saved[0].read_bytes() == data  # kept exactly as received
    assert ctx.user_data[bot.SHEET_KEY] == {"original": str(saved[0]), "pages": 1}
    assert "Got the gamesheet (1 page)" in replies(update)
    assert "compressed" not in replies(update)


def test_compressed_photo_is_accepted_with_a_resend_tip(tmp_path, store):
    small, large = attachment(jpeg((320, 240))), attachment(jpeg((1280, 960)))
    update = fake_update(photo=[small, large])
    asyncio.run(bot.receive_sheet(tmp_path, store)(update, context()))
    large.get_file.assert_awaited_once()  # took the largest size
    small.get_file.assert_not_called()
    assert "Got the gamesheet" in replies(update)
    assert "send it again as a file" in replies(update)


def test_unreadable_file_is_refused_and_not_saved(tmp_path, store):
    update, ctx = fake_update(document=attachment(b"not an image", file_name="notes.txt")), context()
    asyncio.run(bot.receive_sheet(tmp_path, store)(update, ctx))
    assert "can't read that file" in replies(update)
    assert not list(tmp_path.iterdir()) and bot.SHEET_KEY not in ctx.user_data


def test_file_over_20_mb_is_refused_before_download(tmp_path, store):
    big = attachment(b"", file_name="huge.pdf", file_size=bot.MAX_FILE_BYTES + 1)
    update = fake_update(document=big)
    asyncio.run(bot.receive_sheet(tmp_path, store)(update, context()))
    big.get_file.assert_not_called()
    assert "over 20 MB" in replies(update)


# --- reading the gamesheet ---


def test_sheet_is_read_and_described(tmp_path, store):
    player = Player(
        team=Team.AWAY,
        jersey_number=Reading[str](value="9", confidence=Confidence.HIGH),
        name=Reading[str](value="Testy McTestface", confidence=Confidence.MEDIUM),
    )
    reason = Reading[SendOffReason](value=SendOffReason.VIOLENT_CONDUCT, confidence=Confidence.HIGH)
    sheet = Gamesheet(send_offs=[SendOff(player=player, reason=reason)])
    reader = SimpleNamespace(read=AsyncMock(return_value=Extraction(sheet, Usage("m", 1, 1, None))))
    update, ctx = fake_update(document=attachment(jpeg(), file_name="a.jpg")), context()
    asyncio.run(bot.receive_sheet(tmp_path, store, reader)(update, ctx))
    assert ctx.user_data[bot.SHEET_KEY]["gamesheet"] is sheet
    assert "away #9 Testy McTestface ❓, ID ❓, minute ❓, reason: Violent conduct" in replies(update)


def test_reply_says_when_a_fallback_model_read_the_sheet():
    assert "gemini-x read this" in bot.describe(Gamesheet(), fallback_model="gemini-x")
    assert "read this" not in bot.describe(Gamesheet())


def test_failed_reading_keeps_the_saved_sheet(tmp_path, store):
    reader = SimpleNamespace(read=AsyncMock(side_effect=ExtractionError("gemini_busy", "Gemini returned 503")))
    update, ctx = fake_update(document=attachment(jpeg(), file_name="a.jpg")), context()
    asyncio.run(bot.receive_sheet(tmp_path, store, reader)(update, ctx))
    assert "Gemini is busy" in replies(update)
    assert len(list(tmp_path.iterdir())) == 1
    assert "gamesheet" not in ctx.user_data[bot.SHEET_KEY]


def test_without_a_key_it_says_so(tmp_path, store):
    update = fake_update(document=attachment(jpeg(), file_name="a.jpg"))
    asyncio.run(bot.receive_sheet(tmp_path, store)(update, context()))
    assert "GEMINI_API_KEY is not set" in replies(update)


# --- what the dashboard gets to see ---


def test_read_sheet_is_recorded_without_its_content(tmp_path, store):
    player = Player(team=Team.HOME, name=Reading[str](value="Testy McTestface", confidence=Confidence.HIGH))
    result = Extraction(Gamesheet(players=[player]), Usage("m", 10, 5, 0.01))
    reader = SimpleNamespace(read=AsyncMock(return_value=result))
    update = fake_update(document=attachment(jpeg(), file_name="McTestface.jpg"))
    asyncio.run(bot.receive_sheet(tmp_path, store, reader)(update, context()))
    [sheet] = store.submissions()
    assert (sheet["status"], sheet["players"], sheet["cost_usd"]) == (Status.READ, 1, 0.01)
    assert "players[0].registration_id" in sheet["doubtful"]
    assert "McTestface" not in str(sheet)


def test_failures_are_recorded(tmp_path, store):
    reader = SimpleNamespace(read=AsyncMock(side_effect=[ExtractionError("gemini_busy", "503"), RuntimeError("x")]))
    asyncio.run(bot.receive_sheet(tmp_path, store, reader)(fake_update(document=attachment(jpeg())), context()))
    crashed = fake_update(document=attachment(jpeg()))
    with pytest.raises(RuntimeError):
        asyncio.run(bot.receive_sheet(tmp_path, store, reader)(crashed, context()))
    asyncio.run(bot.receive_sheet(tmp_path, store)(fake_update(document=attachment(b"junk")), context()))
    recorded = [(s["status"], s["problem"]) for s in store.submissions()]
    assert recorded == [
        (Status.REFUSED, "unsupported_file"),
        (Status.FAILED, "bug"),
        (Status.FAILED, "gemini_busy"),
    ]
    assert "Something went wrong on my side" in replies(crashed)


# --- commands ---


def test_cancel_drops_the_report():
    update, ctx = fake_update(), context()
    ctx.user_data[bot.SHEET_KEY] = {"pages": 1}
    asyncio.run(bot.cancel(update, ctx))
    assert bot.SHEET_KEY not in ctx.user_data
    assert "Nothing was sent" in replies(update)


def test_cancel_without_a_report():
    update = fake_update()
    asyncio.run(bot.cancel(update, context()))
    assert "no report in progress" in replies(update)


# --- wiring ---


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_refuses_to_start_without_token(store):
    with pytest.raises(SystemExit, match="TELEGRAM_BOT_TOKEN"):
        bot.build_application(settings(allowed_telegram_user_ids=[ALLOWED]), store)


def test_refuses_to_start_with_empty_allow_list(store):
    with pytest.raises(SystemExit, match="ALLOWED_TELEGRAM_USER_IDS"):
        bot.build_application(settings(telegram_bot_token="123:fake", allowed_telegram_user_ids=[]), store)


def test_application_wires_the_gate_first(tmp_path, store):
    app = bot.build_application(
        settings(telegram_bot_token="123:fake", allowed_telegram_user_ids=[ALLOWED], data_dir=tmp_path),
        store,
    )
    assert isinstance(app.handlers[-1][0], TypeHandler)  # runs before every other group
    commands = {c for h in app.handlers[0] if isinstance(h, CommandHandler) for c in h.commands}
    assert commands == {"start", "help", "new", "cancel"}
    assert any(isinstance(h, MessageHandler) for h in app.handlers[0])


def test_heartbeat_tells_the_dashboard_the_bot_is_up(store):
    async def scenario():
        started, stopped = bot.heartbeat(store)
        await started(None)
        await asyncio.sleep(0.05)
        up = bot_running(store)
        await stopped(None)
        return up, bot_running(store)

    assert asyncio.run(scenario()) == (True, False)


def test_failed_start_is_logged_for_the_dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(logging.root, "handlers", [])
    monkeypatch.setattr(logging.root, "level", logging.root.level)
    with pytest.raises(SystemExit):
        bot.run(settings(allowed_telegram_user_ids=[ALLOWED], data_dir=tmp_path))
    [line] = ActivityStore(tmp_path / "activity.db").logs()
    assert line["level"] == "ERROR" and "TELEGRAM_BOT_TOKEN is not set" in line["message"]
