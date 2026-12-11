"""The question flow through Telegram's handlers, with fake Telegram objects."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram.error import NetworkError

from referee_report_agent import report_chat, telegram_bot
from referee_report_agent.activity import ActivityStore
from referee_report_agent.conversation import ANOTHER, APPROVE, FINISH, REVIEW, SEND, SKIP, DraftStore, Interview
from referee_report_agent.mailer import MailError
from referee_report_agent.pdf import NarrativeTooLong
from referee_report_agent.settings import PROJECT_ROOT
from test_conversation import ANSWERS, CONFIG, sheet

USER = 111
FORM = PROJECT_ROOT / "forms" / "asa_misconduct_2026.pdf"


class Phone:
    """A referee's Telegram: what the bot sent, and a way to tap and type."""

    def __init__(self, folder, forms_dir, config=CONFIG):
        self.activity = ActivityStore(folder / "activity.db")
        self.drafts = DraftStore(folder / "drafts")
        self.mailer = SimpleNamespace(connected=False, send=Mock(return_value="message-id"))
        interview = Interview(config, can_email=lambda: self.mailer.connected)
        self.chat = report_chat.ReportChat(interview, self.drafts, forms_dir, self.activity, self.mailer)
        self.message = SimpleNamespace(
            text=None,
            reply_text=AsyncMock(),
            reply_photo=AsyncMock(),
            reply_document=AsyncMock(),
            chat=SimpleNamespace(send_action=AsyncMock()),
        )
        self.query = None
        sheet_id = self.activity.add_submission(user_id=USER, file_type=".jpg", size_bytes=1, compressed=False)
        asyncio.run(self.chat.begin(self.message, USER, sheet(), sheet_id))

    def update(self, query=None):
        user = SimpleNamespace(id=USER)
        return SimpleNamespace(effective_user=user, effective_message=self.message, callback_query=query)

    @property
    def buttons(self) -> dict[str, str]:
        """Value -> callback data of the last question."""
        markup = self.message.reply_text.call_args.kwargs["reply_markup"]
        data = [button.callback_data for row in markup.inline_keyboard for button in row]
        return {d.split(":", 3)[3]: d for d in data}

    @property
    def last(self) -> str:
        return self.message.reply_text.call_args.args[0]

    def tap(self, value=None, data=None):
        self.query = SimpleNamespace(
            data=data or self.buttons[value],
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            edit_message_reply_markup=AsyncMock(),
        )
        asyncio.run(self.chat.on_button(self.update(self.query), None))

    def type(self, text):
        self.message.text = text
        asyncio.run(self.chat.on_text(self.update(), None))

    def run(self, until=REVIEW):
        interview = Interview(CONFIG)
        while (key := interview.current(self.drafts.load(USER)).key) != until:
            answer = ANSWERS[key]
            if isinstance(answer, str):
                self.type(answer)
            else:
                for value in answer:
                    self.tap(value)


@pytest.fixture
def phone(tmp_path, monkeypatch):
    """Without the real form: a stand-in PDF, so this runs in CI too."""
    (tmp_path / "asa_misconduct_2026.pdf").write_bytes(b"form")
    monkeypatch.setattr(report_chat, "fill", lambda report, form: b"%PDF filled")
    monkeypatch.setattr(report_chat, "preview", lambda pdf: [b"page 1", b"page 2"])
    return Phone(tmp_path, tmp_path)


def report_status(phone) -> str:
    return phone.activity.submissions()[0]["report"]


def test_whole_conversation_ends_with_the_pdf(phone):
    assert phone.last == "Which league is this for?" and report_status(phone) == "in progress"
    phone.run()
    assert phone.message.reply_photo.await_count == 2  # previewed before it can be approved
    phone.message.reply_document.assert_not_called()
    phone.tap(APPROVE)
    sent = phone.message.reply_document.call_args.args[0]
    assert sent.filename == "Misconduct report - Game 1042 - Testy McTestface.pdf"
    texts = [call.args[0] for call in phone.message.reply_text.call_args_list]
    assert any("discipline@edsa.test" in text and "48 hours" in text for text in texts)
    assert report_status(phone) == "PDF ready"
    assert not phone.chat.in_progress(USER)
    phone.tap(FINISH)
    assert phone.drafts.load(USER) is None


# --- email ---


def emails(phone) -> list[tuple[str, str]]:
    return [(call.args[0]["To"], call.args[0]["Subject"]) for call in phone.mailer.send.call_args_list]


def test_only_a_tap_on_send_emails_the_report(phone):
    phone.mailer.connected = True
    phone.run()
    assert "Tapping Send emails this report to:\n• discipline@edsa.test (CC rita@club.test)" in phone.last
    phone.mailer.send.assert_not_called()
    phone.tap(SEND)
    assert emails(phone) == [("discipline@edsa.test", "Misconduct report - EDSA - Game 1042 - 2026-06-08")]
    assert report_status(phone) == "emailed"
    old = phone.query.data
    phone.tap(data=old)  # a second tap must not send it twice
    assert phone.mailer.send.call_count == 1


def test_asking_for_the_pdf_only_does_not_email(phone):
    phone.mailer.connected = True
    phone.run()
    phone.tap(APPROVE)
    phone.mailer.send.assert_not_called()
    phone.message.reply_document.assert_awaited_once()


def test_no_send_button_without_gmail(phone):
    phone.run()
    assert SEND not in phone.buttons


def test_test_mode_emails_only_the_test_address(tmp_path, phone):
    config = CONFIG.model_copy(update={"test_recipient": "me@mail.test"})
    test_phone = Phone(tmp_path / "t", tmp_path, config)
    test_phone.mailer.connected = True
    test_phone.run()
    test_phone.tap(SEND)
    [call] = test_phone.mailer.send.call_args_list
    message = call.args[0]
    assert (message["To"], message["Cc"], message["Bcc"]) == ("me@mail.test", None, None)
    assert message["Subject"].startswith("[TEST] ")


def test_failed_email_can_be_retried_without_sending_twice(phone, monkeypatch):
    monkeypatch.setitem(ANSWERS, "abused", ("yes",))
    monkeypatch.setitem(ANSWERS, "abuse", "Threatened AR1 after the match.")
    phone.mailer.connected = True
    phone.mailer.send.side_effect = ["id-1", MailError("gmail_network", "could not reach Gmail"), "id-2"]
    phone.run()
    send = phone.buttons[SEND]
    phone.tap(data=send)
    assert "not emailed" in phone.last and report_status(phone).startswith("not emailed")
    assert phone.activity.state("mail_problem") == "gmail_network"
    phone.message.reply_document.assert_not_called()
    phone.tap(data=send)
    assert [to for to, _ in emails(phone)] == ["discipline@edsa.test", "abuse@asa.test", "abuse@asa.test"]
    assert report_status(phone) == "emailed" and phone.activity.state("mail_problem") == ""


# --- buttons ---


def test_answer_replaces_the_buttons(phone):
    phone.tap("EDSA")
    assert "➡️ EDSA" in phone.query.edit_message_text.call_args.args[0]


def test_old_button_is_refused(phone):
    first = phone.buttons["EDSA"]
    phone.tap("EDSA")
    answers = dict(phone.drafts.load(USER).answers)
    phone.tap(data=first)
    phone.query.answer.assert_awaited_once_with("That question is already answered.")
    assert phone.drafts.load(USER).answers == answers


def test_button_of_a_closed_report(phone):
    data = phone.buttons["EDSA"]
    assert phone.chat.drop(USER) and report_status(phone) == "dropped"
    phone.tap(data=data)
    phone.query.answer.assert_awaited_once_with("That report is closed.")


def test_answer_is_kept_when_telegram_fails(phone):
    phone.message.reply_text.side_effect = NetworkError("offline")
    data = phone.message.reply_text.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    with pytest.raises(NetworkError):
        phone.tap(data=data)
    assert phone.drafts.load(USER).answers == {"league": "EDSA"}


def test_drop_at_review(phone):
    phone.run()
    phone.tap(SKIP)
    assert phone.drafts.load(USER) is None and "Nothing was sent" in phone.last


def test_too_long_narrative_asks_what_to_shorten(phone, monkeypatch):
    def too_long(report, form):
        raise NarrativeTooLong

    monkeypatch.setattr(report_chat, "fill", too_long)
    phone.run(until="edit_menu")
    assert "too long" in phone.last and "_edit:description" in phone.buttons


def test_missing_form_keeps_the_answers(tmp_path):
    phone = Phone(tmp_path, tmp_path)
    phone.run()
    assert "asa_misconduct_2026.pdf is missing" in phone.last
    assert phone.drafts.load(USER).answers


def test_new_sheet_does_not_throw_away_answers(phone, tmp_path):
    phone.tap("EDSA")
    handler = telegram_bot.receive_sheet(tmp_path / "uploads", phone.activity, None, phone.chat)
    asyncio.run(handler(phone.update(), None))
    texts = [call.args[0] for call in phone.message.reply_text.call_args_list]
    assert any("report in progress" in text for text in texts)
    assert len(phone.activity.submissions()) == 1


def test_error_handler_does_not_log_report_content(phone, caplog):
    try:
        raise ValueError("Testy McTestface")
    except ValueError as e:
        asyncio.run(telegram_bot.on_error(None, SimpleNamespace(error=e)))
    assert "unexpected ValueError" in caplog.text and "test_report_chat.py" in caplog.text
    assert "\nValueError: Testy" not in caplog.text


@pytest.mark.skipif(not FORM.exists(), reason="the league's form is not in the repository")
def test_real_form(tmp_path):
    phone = Phone(tmp_path, FORM.parent)
    phone.run()
    assert phone.message.reply_photo.await_count >= 2
    phone.tap(APPROVE)
    assert phone.message.reply_document.call_args.args[0].input_file_content.startswith(b"%PDF")
    phone.tap(ANOTHER)
    assert phone.last == "Who is this report about?"
