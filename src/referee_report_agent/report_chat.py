"""Runs the `conversation` in Telegram: shows each question with its buttons, then the preview and the PDF.

The draft is saved before anything is sent, so a lost connection or a restart never loses an answer.
"""

import asyncio
import contextlib
import logging
import re
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Message, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from .activity import ActivityStore
from .conversation import (
    APPROVE,
    BY_KEY,
    DONE,
    EDIT_FIELD,
    EDIT_MENU,
    FINISH,
    REVIEW,
    SEND,
    SKIP,
    Draft,
    DraftStore,
    Interview,
    Prompt,
)
from .diagnosis import reply_for
from .mailer import GmailSender, MailError, compose
from .models import Gamesheet
from .pdf import NarrativeTooLong, fill, preview

log = logging.getLogger(__name__)

BUTTON_PREFIX = "d:"


def keyboard(draft: Draft, prompt: Prompt) -> InlineKeyboardMarkup | None:
    """One button per row, except a card's "change this field" buttons, which go two to a row."""
    rows: list[list[InlineKeyboardButton]] = []
    for label, value in prompt.buttons:
        button = InlineKeyboardButton(label, callback_data=f"{BUTTON_PREFIX}{draft.id}:{prompt.key}:{value}")
        pairs = value.startswith(EDIT_FIELD) and rows and len(rows[-1]) == 1
        if pairs and EDIT_FIELD in rows[-1][0].callback_data:
            rows[-1].append(button)
        else:
            rows.append([button])
    return InlineKeyboardMarkup(rows) if rows else None


class ReportChat:
    def __init__(
        self, interview: Interview, drafts: DraftStore, forms_dir: Path, activity: ActivityStore, mailer: GmailSender
    ):
        self._mailer = mailer
        self._interview = interview
        self._drafts = drafts
        self._forms_dir = forms_dir
        self._activity = activity

    # --- called by the bot ---

    async def begin(self, message: Message, user_id: int, sheet: Gamesheet, sheet_id: int) -> None:
        draft = Draft(sheet=sheet, sheet_id=sheet_id)
        self._save(user_id, draft, "in progress")
        await self._ask(message, user_id, draft)

    def in_progress(self, user_id: int) -> bool:
        """True when starting over would throw away answers."""
        draft = self._drafts.load(user_id)
        return draft is not None and bool(draft.answers) and not draft.approved

    async def ask_again(self, message: Message, user_id: int) -> None:
        if draft := self._drafts.load(user_id):
            await self._ask(message, user_id, draft)

    def drop(self, user_id: int) -> bool:
        """Forget the current report. False when there was none, or it was already finished."""
        draft = self._drafts.load(user_id)
        self._drafts.delete(user_id)
        if draft is None or draft.approved:
            return False
        self._record(draft, "dropped")
        return True

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
        """Take a typed answer. False when no report is open."""
        message, user_id = update.effective_message, update.effective_user.id
        draft = self._drafts.load(user_id)
        if draft is None:
            return False
        if problem := self._interview.write(draft, message.text):
            await message.reply_text(problem)
            if self._interview.current(draft).buttons:
                await self._ask(message, user_id, draft)
            return True
        self._drafts.save(user_id, draft)
        await self._ask(message, user_id, draft)
        return True

    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query, user_id = update.callback_query, update.effective_user.id
        draft_id, key, value = query.data.removeprefix(BUTTON_PREFIX).split(":", 2)
        draft = self._drafts.load(user_id)
        if draft is None or draft.id != draft_id:
            await query.answer("That report is closed.")
            await self._close(query)
            return
        before = self._interview.current(draft)
        if problem := self._interview.press(draft, key, value):
            await query.answer(problem)
            return
        self._drafts.save(user_id, draft)
        await query.answer()

        message = update.effective_message
        if key == REVIEW and value in (SEND, APPROVE):
            await self._finish(message, user_id, draft, query, email=value == SEND)
        elif key == REVIEW and value == SKIP:
            self.drop(user_id)
            await self._close(query)
            await message.reply_text("Report dropped. Nothing was sent.")
        elif value == FINISH:
            self._drafts.delete(user_id)
            await self._close(query)
            await message.reply_text("Done. Send me another gamesheet whenever you need to.")
        elif key in BY_KEY and BY_KEY[key].several and value != DONE:
            with contextlib.suppress(BadRequest):  # "message is not modified" after a double tap
                await query.edit_message_reply_markup(keyboard(draft, self._interview.current(draft)))
        else:
            chosen = next(label for label, v in before.buttons if v == value)
            if value == DONE:
                chosen = ", ".join(label[2:].strip() for label, _ in before.buttons if label.startswith("☑"))
            await self._close(query, f"{before.text}\n\n➡️ {chosen}")
            await self._ask(message, user_id, draft)

    # --- sending ---

    async def _close(self, query, text: str | None = None) -> None:
        """Take the buttons off an answered question, and show the answer."""
        with contextlib.suppress(BadRequest):  # too old to edit, or already closed
            if text:
                await query.edit_message_text(text)
            else:
                await query.edit_message_reply_markup(None)

    async def _ask(self, message: Message, user_id: int, draft: Draft) -> None:
        prompt = self._interview.current(draft)
        if prompt.key == REVIEW:
            pdf = await self._pdf(message, user_id, draft)
            if pdf is None:
                return
            for number, page in enumerate(await asyncio.to_thread(preview, pdf), start=1):
                await message.reply_photo(InputFile(page, filename=f"page-{number}.png"))
        await message.reply_text(prompt.text, reply_markup=keyboard(draft, prompt))

    async def _pdf(self, message: Message, user_id: int, draft: Draft) -> bytes | None:
        """The filled form. If that is impossible, says why and returns None."""
        await message.chat.send_action(ChatAction.UPLOAD_DOCUMENT)
        form = self._interview.config.form_path(str(draft.answers["league"]), self._forms_dir)
        if not form.exists():
            log.error("form PDF missing: %s", form.name)
            await message.reply_text(
                f"I can't fill the report: the form {form.name} is missing from the forms folder. "
                "Your answers are saved; add the form, then send me any message."
            )
            return None
        try:
            return await asyncio.to_thread(fill, self._interview.report(draft), form)
        except NarrativeTooLong:
            draft.editing = EDIT_MENU
            self._drafts.save(user_id, draft)
            menu = self._interview.current(draft)
            await message.reply_text(
                "The text is too long for the form. Choose an answer to shorten.", reply_markup=keyboard(draft, menu)
            )
            return None

    async def _finish(self, message: Message, user_id: int, draft: Draft, query, *, email: bool) -> None:
        """Deliver the report. `email` is True only for a tap on Send under the preview; nothing else emails."""
        pdf = await self._pdf(message, user_id, draft)
        if pdf is None:
            return
        if email and not await self._email(message, user_id, draft, pdf):
            return  # still at the review, so the referee can tap Send again
        draft.approved = True
        self._save(user_id, draft, "emailed" if email else "PDF ready")
        await self._close(query)
        await message.reply_document(InputFile(pdf, filename=file_name(self._interview, draft)))
        heading = "✅ Emailed to:" if email else "✅ Here is the finished report. I did not email it; it has to go to:"
        await message.reply_text("\n".join([heading, *self._interview.recipients(draft)]))
        await self._ask(message, user_id, draft)

    async def _email(self, message: Message, user_id: int, draft: Draft, pdf: bytes) -> bool:
        report, config = self._interview.report(draft), self._interview.config
        for route in self._interview.routes(draft):
            recipient = ", ".join(route.to)
            if recipient in draft.sent_to:
                continue  # went out before an earlier attempt failed on the next one
            email = compose(config, report, route, pdf, file_name(self._interview, draft))
            try:
                await asyncio.to_thread(self._mailer.send, email)
            except MailError as e:
                log.error("report not emailed: %s", e)
                self._activity.set_state("mail_problem", e.problem)
                self._record(draft, f"not emailed ({e})")
                await message.reply_text(reply_for(e.problem))
                return False
            draft.sent_to.append(recipient)
            self._drafts.save(user_id, draft)
        self._activity.set_state("mail_problem", "")
        return True

    # --- records ---

    def _save(self, user_id: int, draft: Draft, progress: str) -> None:
        self._drafts.save(user_id, draft)
        self._record(draft, progress)

    def _record(self, draft: Draft, progress: str) -> None:
        if draft.sheet_id is not None:
            self._activity.update(draft.sheet_id, report=progress)


def file_name(interview: Interview, draft: Draft) -> str:
    report = interview.report(draft)
    game = f"Game {report.game_number}" if report.game_number else report.match_date
    name = f"Misconduct report - {game} - {report.name}"
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", name)[:120] + ".pdf"
