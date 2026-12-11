"""The questions between reading a gamesheet and a finished report (tasks T26, T27, T29, T31, T32).

Nothing here knows about Telegram. An `Interview` looks at a `Draft` and says what to ask next; the channel shows it
and passes the answer back. There is no stored position: the next question is always the first one in `QUESTIONS`
that applies and has no answer yet, so editing an answer simply re-asks whatever that change makes necessary.

The narrative is put together from the referee's own words and choices. Nothing is rephrased or added. A ready-made
description (config/narrative_templates.yaml) is the referee's own wording too, and is used only when they tap it.
"""

import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from .laws import CAUTION_LABELS, SEND_OFF_LABELS, CautionReason, SendOffReason
from .leagues import LeagueConfig, Route
from .models import Gamesheet, Player, Reading, SendOff, Team
from .narrative_templates import Templates, load_templates, placeholders
from .pdf import text_fields, unprintable
from .report import AfterDismissal, DismissedPerson, MisconductReport, Timing

log = logging.getLogger(__name__)

# Button values with a meaning of their own; every other value is an answer.
SKIP, USE, OK, DONE = "_skip", "_use", "_ok", "_done"
EDIT_FIELD = "_edit:"  # followed by the key of the question to re-ask
SEND, APPROVE, EDIT, BACK, ANOTHER, FINISH = "_send", "_approve", "_edit", "_back", "_another", "_finish"

# Prompts that are not questions about the report
REVIEW, EDIT_MENU, APPROVED = "review", "edit_menu", "approved"

SHORT, LONG = 100, 3000  # characters


class Draft(BaseModel):
    """A report in progress. Plain data, so it can be saved as JSON after every answer."""

    id: str = Field(default_factory=lambda: secrets.token_hex(3))  # ties buttons to this draft
    sheet_id: int | None = None  # the dashboard's record of the gamesheet
    sheet: Gamesheet = Field(default_factory=Gamesheet)
    answers: dict[str, str | list[str]] = Field(default_factory=dict)
    editing: str | None = None  # question being re-asked, or EDIT_MENU
    picked: list[str] = Field(default_factory=list)  # ticks so far in a "choose all that apply" question
    approved: bool = False
    sent_to: list[str] = Field(default_factory=list)  # recipients already emailed, so a retry skips them


@dataclass(frozen=True)
class Prompt:
    key: str
    text: str
    buttons: list[tuple[str, str]] = field(default_factory=list)  # (label, value), one per row


Options = list[tuple[str, str]]  # (value, label)


@dataclass(frozen=True)
class Question:
    key: str
    label: str  # for cards and the edit menu
    text: str = ""
    applies: Callable[["Interview", Draft], bool] = lambda i, d: True
    options: Callable[["Interview", Draft], Options] | None = None  # None: typed answer
    several: bool = False  # choose all that apply
    card: tuple[str, ...] = ()  # keys shown together for one confirmation
    optional: bool = False
    long: bool = False
    check: Callable[[str], str | None] | None = None  # returns what is wrong with a typed answer


# --- when a question applies ---


def _missing(key: str, *also: Callable[["Interview", Draft], bool]):
    """Ask only when neither the sheet nor the referee has given a value."""
    return lambda i, d: all(test(i, d) for test in also) and not i.known(d, key)


def _never(i: "Interview", d: Draft) -> bool:
    return False  # only reachable through a card's edit buttons


def _is_player(i: "Interview", d: Draft) -> bool:
    return i.person(d) is DismissedPerson.PLAYER


def _is_official(i: "Interview", d: Draft) -> bool:
    return i.person(d) is DismissedPerson.TEAM_OFFICIAL


def _not_player(i: "Interview", d: Draft) -> bool:
    return not _is_player(i, d)


def _answer_is(key: str, *values: str):
    return lambda i, d: d.answers.get(key) in values


# --- checks on typed answers ---


def _check_minute(text: str) -> str | None:
    if text.isascii() and text.isdigit() and int(text) <= 150:
        return None
    return "Send the minute as a whole number from 0 to 150. For 90+2, send 92."


def _check_id(text: str) -> str | None:
    if re.fullmatch(r"[A-Za-z0-9-]{3,20}", text):
        return None
    return "A registration ID has 3 to 20 letters, digits or dashes, with no spaces. Check it and send it again."


def _check_jersey(text: str) -> str | None:
    return None if re.fullmatch(r"#?\d{1,3}", text) else "Send the jersey number only, for example 7."


def _check_description(text: str) -> str | None:
    return None if len(text) >= 20 else "That is very short. Describe what happened in 2-3 sentences."


# --- options ---


def _labels(labels: dict) -> Options:
    return [(value.value, label) for value, label in labels.items()]


def _leagues(i: "Interview", d: Draft) -> Options:
    return [(key, league.display) for key, league in i.config.leagues.items()]


def _persons(i: "Interview", d: Draft) -> Options:
    on_sheet = []
    for index, send_off in enumerate(d.sheet.send_offs):
        player = i.with_roster(d, send_off.player)
        jersey = f"#{player.jersey_number.value} " if player.jersey_number.value else ""
        on_sheet.append((f"s{index}", f"🟥 {jersey}{player.name.value or 'name unreadable'} ({player.team.value})"))
    other = "Another player" if on_sheet else "A player"
    return [*on_sheet, ("player", other), ("team_official", "A team official"), ("spectator", "A spectator")]


def _teams(i: "Interview", d: Draft) -> Options:
    teams = [(team.value, f"{i.known(d, f'{team}_team') or '?'} ({team.value})") for team in Team]
    return teams if i.person(d) is not DismissedPerson.SPECTATOR else [*teams, ("none", "Neither / not known")]


def _reasons(i: "Interview", d: Draft) -> Options:
    options = _labels(SEND_OFF_LABELS)
    if _is_player(i, d):
        options = [o for o in options if o[0] != SendOffReason.OTHER_TEAM_OFFICIAL_OFFENCE]
    return options


def _template_asks(name: str):
    """The ready-made description for the chosen reason needs this detail."""

    def applies(i: "Interview", d: Draft) -> bool:
        template = i.templates.get(d.answers.get("reason"))  # type: ignore[arg-type]
        return template is not None and name in placeholders(template)

    return applies


CONTACT = {"careless": "careless", "reckless": "reckless", "serious_foul_play": "serious foul play"}


def _fixed(*options: tuple[str, str]):
    return lambda i, d: list(options)


_YES_NO = _fixed(("no", "No"), ("yes", "Yes"))
_PLAYING = ("first_half", "second_half")
_PHYSICAL = (
    SendOffReason.SERIOUS_FOUL_PLAY,
    SendOffReason.VIOLENT_CONDUCT,
    SendOffReason.BITING_OR_SPITTING,
    SendOffReason.BOARDING,
)
_VIEW_MATTERS = (*_PHYSICAL, SendOffReason.DOGSO_HANDBALL, SendOffReason.DOGSO_FREE_KICK_OFFENCE)
_NEEDS_DETAILS = {AfterDismissal.FURTHER_MISCONDUCT, AfterDismissal.RETURNED_AT_END}  # says the form
_second_caution = _answer_is("reason", SendOffReason.SECOND_CAUTION)

MATCH_CARD = (
    "game_number",
    "match_date",
    "start_time",
    "end_time",
    "venue",
    "age_group",
    "division",
    "home_team",
    "away_team",
)
PLAYER_CARD = ("team", "jersey_number", "name", "registration_id")
OFFICIALS_CARD = ("referee", "assistant_referee_1", "assistant_referee_2", "fourth_official")

QUESTIONS: list[Question] = [
    # A. Match
    Question("league", "League", "Which league is this for?", options=_leagues),
    Question("match_date", "Date", "What was the match date?", _missing("match_date")),
    Question("home_team", "Home team", "Which team was at home?", _missing("home_team")),
    Question("away_team", "Away team", "Which team was away?", _missing("away_team")),
    Question("game_number", "Game number", "What is the game number?", _missing("game_number"), optional=True),
    Question("age_group", "Age group", "Which age group? For example U15.", _missing("age_group"), optional=True),
    Question("division", "Division", "Which division or tier?", _missing("division"), optional=True),
    Question("start_time", "Start time", "When did the match start?", _never, optional=True),
    Question("end_time", "End time", "When did the match end?", _never, optional=True),
    Question("venue", "Venue", "Where was the match played?", _never, optional=True),
    Question("match_ok", "Match details", "Are the match details right?", card=MATCH_CARD),
    # B. Who
    Question("person", "Who was dismissed", "Who is this report about?", options=_persons),
    Question("team", "Team", "Which team were they with?", _missing("team"), _teams),
    Question(
        "jersey_number",
        "Jersey number",
        "What was the player's jersey number?",
        _missing("jersey_number", _is_player),
        optional=True,
        check=_check_jersey,
    ),
    Question("name", "Name", "What is the player's full name?", _missing("name", _is_player)),
    Question(
        "registration_id",
        "Registration ID",
        "Please type the player's registration ID.",
        _missing("registration_id", _is_player),
        optional=True,
        check=_check_id,
    ),
    Question(
        "player_ok", "Player", "Is this the right player? Check the ID digit by digit.", _is_player, card=PLAYER_CARD
    ),
    Question("other_name", "Name", "What is the person's name?", _not_player, optional=True),
    Question("position", "Role", "What is their role? For example head coach.", _is_official),
    # C. The incident
    Question(
        "timing",
        "When it happened",
        "When did it happen?",
        options=_fixed(
            ("before", "Before the match"),
            ("first_half", "First half"),
            ("half_time", "Half-time"),
            ("second_half", "Second half"),
            ("after", "After the match"),
        ),
    ),
    Question("minute", "Minute", "In which minute of the match?", _answer_is("timing", *_PLAYING), check=_check_minute),
    Question("reason", "Reason", "What was the reason for the dismissal?", options=_reasons),
    Question(
        "caution_1_minute",
        "First caution: minute",
        "In which minute was the first caution?",
        _second_caution,
        check=_check_minute,
    ),
    Question(
        "caution_1_reason",
        "First caution: reason",
        "What was the first caution for?",
        _second_caution,
        lambda i, d: _labels(CAUTION_LABELS),
    ),
    Question(
        "caution_2_reason",
        "Second caution: reason",
        "What was the second caution for?",
        _second_caution,
        lambda i, d: _labels(CAUTION_LABELS),
    ),
    Question(
        "contact",
        "How the contact was judged",
        "How would you judge the contact?",
        _template_asks("contact"),
        lambda i, d: [
            ("careless", "Careless"),
            ("reckless", "Reckless"),
            ("serious_foul_play", "Serious foul play (excessive force)"),
        ],
    ),
    Question(
        "description",
        "What happened",
        "Describe what happened in 2-3 sentences. Your text goes into the report exactly as you write it.",
        long=True,
        check=_check_description,
    ),
    Question(
        "exact_words",
        "Exact words or gestures",
        "What exact words or gestures were used? Quote them as said; the report needs the exact words.",
        _answer_is("reason", SendOffReason.OFFENSIVE_LANGUAGE_OR_ACTIONS),
        long=True,
    ),
    Question("injured", "Injury", "Was anyone injured?", _answer_is("reason", *_PHYSICAL), _YES_NO),
    Question(
        "injury",
        "Injury details",
        "Who was injured, and how? Was treatment needed?",
        lambda i, d: _answer_is("reason", *_PHYSICAL)(i, d) and _answer_is("injured", "yes")(i, d),
        long=True,
    ),
    Question(
        "view",
        "Your position and view",
        "Where were you, and was your view clear?",
        _answer_is("reason", *_VIEW_MATTERS),
        optional=True,
        long=True,
    ),
    # D. After the dismissal
    Question(
        "after_dismissal",
        "After the dismissal",
        "What did they do after the dismissal? Tap all that apply, then Done.",
        options=_fixed(
            (AfterDismissal.LEFT_WITHOUT_INCIDENT, "Left without incident"),
            (AfterDismissal.KEPT_DISPUTING, "Kept disputing the decision"),
            (AfterDismissal.FURTHER_MISCONDUCT, "Committed further misconduct"),
            (AfterDismissal.RETURNED_AT_END, "Came back at the end of the match"),
        ),
        several=True,
    ),
    Question(
        "after_details",
        "After the dismissal: details",
        "Describe what they did after the dismissal, with exact words if anything was said.",
        lambda i, d: bool(_NEEDS_DETAILS & set(d.answers.get("after_dismissal", []))),
        long=True,
    ),
    Question("abused", "Official abused or threatened", "Was a match official abused or threatened?", options=_YES_NO),
    Question(
        "abuse",
        "Abuse or threat details",
        "Who was abused or threatened, and how? Quote the exact words.",
        _answer_is("abused", "yes"),
        long=True,
    ),
    Question(
        "match_end",
        "How the match ended",
        "Did the match finish?",
        options=_fixed(("completed", "Yes, it was completed"), ("abandoned", "No, it was abandoned")),
    ),
    Question(
        "abandoned_minute",
        "Abandoned in minute",
        "In which minute was it abandoned?",
        _answer_is("match_end", "abandoned"),
        check=_check_minute,
    ),
    # E. Officials
    Question("referee", "Referee", "Who was the referee?", _never),
    Question("assistant_referee_1", "Assistant referee 1", "Who was assistant referee 1?", _never, optional=True),
    Question("assistant_referee_2", "Assistant referee 2", "Who was assistant referee 2?", _never, optional=True),
    Question("fourth_official", "4th official", "Who was the 4th official?", _never, optional=True),
    Question("officials_ok", "Match officials", "Are the match officials right?", card=OFFICIALS_CARD),
]
BY_KEY = {question.key: question for question in QUESTIONS}

_PERSON_KEYS = (*PLAYER_CARD, "player_ok", "other_name", "position", "reason")  # depend on who it is
_KEPT_FOR_NEXT_PERSON = {"league", "match_ok", *MATCH_CARD, "match_end", "abandoned_minute", "officials_ok"}
_KEPT_FOR_NEXT_PERSON |= set(OFFICIALS_CARD)


class Interview:
    def __init__(
        self,
        config: LeagueConfig,
        can_email: Callable[[], bool] = lambda: False,
        templates: Templates | None = None,
    ):
        self.config = config
        self._can_email = can_email
        self.templates = load_templates() if templates is None else templates

    # --- what is known ---

    def person(self, d: Draft) -> DismissedPerson | None:
        who = d.answers.get("person")
        if not who:
            return None
        return DismissedPerson(who) if who in set(DismissedPerson) else DismissedPerson.PLAYER

    def send_off(self, d: Draft) -> SendOff | None:
        """The card on the sheet this report is about, if any."""
        who = str(d.answers.get("person", ""))
        return d.sheet.send_offs[int(who[1:])] if re.fullmatch(r"s\d+", who) else None

    def roster_row(self, d: Draft, team: str | None, jersey: str | None) -> Player | None:
        """The roster row with this number, unless there is none or more than one."""
        rows = [p for p in d.sheet.players if jersey and p.team == team and p.jersey_number.value == jersey]
        return rows[0] if len(rows) == 1 else None

    def with_roster(self, d: Draft, player: Player) -> Player:
        """Fill a card entry's empty name or ID from the roster. The referee confirms it on the player card."""
        row = self.roster_row(d, player.team, player.jersey_number.value)
        if row is None:
            return player
        gaps = {k: getattr(row, k) for k in ("name", "registration_id") if getattr(player, k).value is None}
        return player.model_copy(update=gaps)

    def _reading(self, d: Draft, key: str) -> Reading | None:
        """What the sheet says for a question."""
        if key == "match_date":
            return d.sheet.match.date
        if key in MATCH_CARD:
            return getattr(d.sheet.match, key)
        if key == "referee":
            return Reading[str].from_referee(self.config.referee.name)  # the person using the bot
        if key in OFFICIALS_CARD:
            return getattr(d.sheet.officials, key)
        if key in PLAYER_CARD:
            return self._player_reading(d, key)
        if key in ("minute", "reason"):
            send_off = self.send_off(d)
            return getattr(send_off, key) if send_off else None
        if found := re.fullmatch(r"caution_([12])_(minute|reason)", key):
            cautions = self.cautions(d)
            index = int(found[1]) - 1
            return getattr(cautions[index], found[2]) if index < len(cautions) else None
        return None

    def _player_reading(self, d: Draft, key: str) -> Reading | None:
        send_off = self.send_off(d)
        if send_off:
            if key == "team":
                return Reading[str](value=send_off.player.team.value)
            player = send_off.player
            jersey = d.answers.get("jersey_number")
            if jersey and jersey != player.jersey_number.value:  # corrected: the entry's own row no longer counts
                player = player.model_copy(update={"jersey_number": Reading[str].from_referee(str(jersey))})
            if d.answers.get("team"):
                player = player.model_copy(update={"team": Team(d.answers["team"])})
            return getattr(self.with_roster(d, player), key)
        if key in ("name", "registration_id") and _is_player(self, d):
            row = self.roster_row(d, d.answers.get("team"), d.answers.get("jersey_number"))
            return getattr(row, key) if row else None
        return None

    def known(self, d: Draft, key: str) -> str | None:
        """The referee's answer, else what the sheet says. An answer of "" means skipped."""
        if key in d.answers:
            return d.answers[key]
        reading = self._reading(d, key)
        return None if reading is None or reading.value is None else str(reading.value)

    def cautions(self, d: Draft) -> list:
        """Cautions on the sheet for the dismissed player, in time order."""
        team, jersey = self.known(d, "team"), self.known(d, "jersey_number")
        mine = [c for c in d.sheet.cautions if jersey and c.player.team == team]
        mine = [c for c in mine if c.player.jersey_number.value == jersey]
        return sorted(mine, key=lambda c: c.minute.value if c.minute.value is not None else 999)

    # --- what to ask ---

    def current(self, d: Draft) -> Prompt:
        if d.approved:
            buttons = [("Report another dismissal from this game", ANOTHER), ("Finish", FINISH)]
            return Prompt(APPROVED, "Is there another dismissal to report from this game?", buttons)
        if d.editing == EDIT_MENU:
            return self._edit_menu(d)
        if d.editing and d.editing not in BY_KEY:  # a draft saved before that question was removed
            d.editing, d.picked = None, []
        question = BY_KEY[d.editing] if d.editing else self._next_question(d)
        return self._ask(d, question) if question else self._review(d)

    def _next_question(self, d: Draft) -> Question | None:
        return next((q for q in QUESTIONS if q.key not in d.answers and q.applies(self, d)), None)

    def _ask(self, d: Draft, q: Question) -> Prompt:
        if q.card:
            return self._card(d, q)
        reading = self._reading(d, q.key)
        suggestion = None if reading is None or reading.value is None else str(reading.value)
        question, buttons = q.text, []
        if d.editing and (current := self._display(d, q.key)):
            question = f"{q.text}\n\nNow: {current}"
        text = question
        if q.options:
            for value, label in q.options(self, d):
                if q.several:
                    label = f"{'☑️' if value in d.picked else '⬜'} {label}"
                elif value == suggestion:
                    label = f"📄 {label}"
                    text = f"{question}\n📄 = what I read on the sheet"
                buttons.append((label, value))
            if q.several:
                buttons.append(("Done", DONE))
        elif suggestion:
            buttons.append((f"📄 {suggestion} (from the sheet)", USE))
        elif q.key == "description" and (ready := self.ready_description(d)):
            text = (
                f"{text}\n\nReady-made description for this reason:\n\n{ready}\n\n"
                'Tap "Use this text", or type your own. To change a few words, copy it, edit it and send it.'
            )
            buttons.append(("✅ Use this text", USE))
        if q.optional:
            buttons.append(("Skip", SKIP))
        if d.editing:
            buttons.append(("↩️ Keep it as it is", BACK))
        return Prompt(q.key, text, buttons)

    def _card(self, d: Draft, q: Question) -> Prompt:
        lines = [q.text, ""]
        for key in q.card:
            reading = self._reading(d, key)
            doubt = " ❓" if key not in d.answers and (reading is None or reading.needs_referee) else ""
            if key == "team":
                doubt = ""  # always chosen by the referee or implied by the card entry
            lines.append(f"{BY_KEY[key].label}: {self._display(d, key) or '-'}{doubt}")
        if q.key == "player_ok":
            lines += self._roster_warnings(d)
        lines += ["", "❓ = not sure or not found. Tap a field to change it."]
        buttons = [("✅ All correct", OK)]
        buttons += [(f"✏️ {BY_KEY[key].label}", f"{EDIT_FIELD}{key}") for key in q.card]
        return Prompt(q.key, "\n".join(lines), buttons)

    def _roster_warnings(self, d: Draft) -> list[str]:
        registration_id = self.known(d, "registration_id")
        if registration_id and _check_id(registration_id):
            return ["⚠️ This registration ID has an unusual format. Check it against the sheet."]
        row = self.roster_row(d, self.known(d, "team"), self.known(d, "jersey_number"))
        if row is None:
            return ["⚠️ I can't find this jersey number on the team's roster."] if d.sheet.players else []
        return [
            f"⚠️ The roster shows a different {BY_KEY[key].label.lower()} for this number: {getattr(row, key).value}"
            for key in ("name", "registration_id")
            if getattr(row, key).value and self.known(d, key) and getattr(row, key).value != self.known(d, key)
        ]

    def _display(self, d: Draft, key: str) -> str:
        """A question's answer as the referee would say it."""
        value = self.known(d, key)
        if key == "team" and value in set(Team):
            return f"{self.known(d, f'{value}_team') or '?'} ({value})"
        options = BY_KEY[key].options
        if options and value:
            labels = dict(options(self, d))
            return ", ".join(labels.get(v, v) for v in (value if isinstance(value, list) else [value]))
        return value or ""

    def _review(self, d: Draft) -> Prompt:
        warnings = self.warnings(d)
        lines = ["Please check the report above.", *warnings]
        buttons = [("✏️ Change something", EDIT), ("🗑 Drop it", SKIP)]
        if self._can_email():
            lines += ["", "Tapping Send emails this report to:", *self.recipients(d)]
            buttons = [("📧 Send", SEND), ("📄 Only give me the PDF", APPROVE), *buttons]
        else:
            lines += ["", "Nothing is sent to the league: when you approve it, I give you the PDF."]
            buttons = [("✅ Approve", APPROVE), *buttons]
        return Prompt(REVIEW, "\n".join(lines), buttons)

    def recipients(self, d: Draft) -> list[str]:
        """The exact addresses a report goes to, one line per email."""
        lines = []
        for route in self.routes(d):
            cc = f" (CC {', '.join(route.cc)})" if route.cc else ""
            lines.append(f"• {', '.join(route.to)}{cc}, due within {route.deadline_hours} hours of the match")
        if self.config.test_recipient:
            lines.append("🧪 Test mode: this is your test address, not the league's.")
        return lines

    def warnings(self, d: Draft) -> list[str]:
        """Things that look inconsistent. The referee decides; nothing is changed."""
        warnings = []
        second = d.answers.get("reason") == SendOffReason.SECOND_CAUTION
        if _is_player(self, d) and len(self.cautions(d)) >= 2 and not second:
            warnings.append("⚠️ The sheet shows two cautions for this player, but the reason is not a second caution.")
        if second and "minute" in d.answers and int(d.answers["caution_1_minute"]) > int(d.answers["minute"]):
            warnings.append("⚠️ The first caution is later than the dismissal.")
        if bad := unprintable("".join(text_fields(self.report(d)).values())):
            warnings.append(f"⚠️ The form shows these characters as a question mark: {' '.join(bad)}")
        if _is_player(self, d) and not self.known(d, "registration_id"):
            warnings.append("⚠️ The report has no registration ID.")
        return warnings

    def _edit_menu(self, d: Draft) -> Prompt:
        shown = [q for q in QUESTIONS if q.key in d.answers and (q.applies(self, d) or self._team_alone(d, q))]
        buttons = [(q.label, f"{EDIT_FIELD}{q.key}") for q in shown]
        return Prompt(EDIT_MENU, "What do you want to change?", [*buttons, ("↩️ Back to the report", BACK)])

    def _team_alone(self, d: Draft, q: Question) -> bool:
        """The team of a non-player is on no card, so it needs its own entry in the edit menu."""
        return q.key == "team" and not _is_player(self, d)

    # --- taking answers; each returns what is wrong, or None ---

    def press(self, d: Draft, key: str, value: str) -> str | None:
        """A button was tapped on the prompt `key`."""
        prompt = self.current(d)
        if key != prompt.key or value not in {v for _, v in prompt.buttons}:
            return "That question is already answered."
        if key == REVIEW and value == EDIT:
            d.editing = EDIT_MENU
        elif value == BACK:
            d.editing, d.picked = None, []
        elif value == ANOTHER:
            d.answers = {k: v for k, v in d.answers.items() if k in _KEPT_FOR_NEXT_PERSON}
            d.approved, d.sent_to = False, []
        elif value.startswith(EDIT_FIELD):
            self._start_editing(d, value.removeprefix(EDIT_FIELD))
        elif value == USE and key == "description":
            ready = self.ready_description(d)
            return self._accept(d, key, ready) if ready else "That text is no longer available. Please type it."
        elif value == USE:
            return self._accept(d, key, str(self._reading(d, key).value))
        elif value == DONE:
            if not d.picked:
                return "Tap at least one answer first."
            self._store(d, key, d.picked)
        elif BY_KEY.get(key) and BY_KEY[key].several:
            self._toggle(d, value)
        elif key in BY_KEY:
            self._store(d, key, {SKIP: "", OK: "yes"}.get(value, value))
        return None

    def write(self, d: Draft, text: str) -> str | None:
        """The referee typed a message."""
        prompt = self.current(d)
        question = BY_KEY.get(prompt.key)
        if question is None or question.options or question.card:
            return "Please use the buttons for this one."
        return self._accept(d, prompt.key, text)

    def _accept(self, d: Draft, key: str, text: str) -> str | None:
        question = BY_KEY[key]
        text = text.strip() if question.long else " ".join(text.split())
        limit = LONG if question.long else SHORT
        if not text:
            return "Please type an answer."
        if len(text) > limit:
            return f"That is {len(text)} characters; the limit here is {limit}. Please shorten it."
        if bad := unprintable(text):
            return f"The form can't show these characters: {' '.join(bad)} Please write it without them."
        if question.check and (problem := question.check(text)):
            return problem
        self._store(d, key, text.removeprefix("#") if key == "jersey_number" else text)
        return None

    def _store(self, d: Draft, key: str, value: str | list[str]) -> None:
        if key == "person" and d.answers.get("person") != value:
            for other in _PERSON_KEYS:
                d.answers.pop(other, None)
        if key in ("team", "jersey_number") and d.answers.get(key) != value:
            for other in ("name", "registration_id"):  # they belonged to the previous number
                d.answers.pop(other, None)
        for card in ("match_ok", "player_ok", "officials_ok"):  # a changed field has to be confirmed again
            if key in BY_KEY[card].card:
                d.answers.pop(card, None)
        d.answers[key] = value
        d.editing, d.picked = None, []

    def _start_editing(self, d: Draft, key: str) -> None:
        if key not in BY_KEY:  # a button from before that question was removed
            return
        if BY_KEY[key].card:
            d.answers.pop(key, None)  # its turn comes round again
            d.editing = None
        else:
            d.editing = key
            d.picked = list(d.answers.get(key, [])) if BY_KEY[key].several else []

    def _toggle(self, d: Draft, value: str) -> None:
        alone = AfterDismissal.LEFT_WITHOUT_INCIDENT
        if value in d.picked:
            d.picked.remove(value)
        elif value == alone:
            d.picked = [value]
        else:
            d.picked = [v for v in d.picked if v != alone] + [value]

    # --- the result ---

    def report(self, d: Draft) -> MisconductReport:
        def get(key: str) -> str:
            return self.known(d, key) or ""

        person, timing, team = self.person(d), d.answers["timing"], get("team")
        is_player = person is DismissedPerson.PLAYER
        identity = {DismissedPerson.PLAYER: "registration_id", DismissedPerson.TEAM_OFFICIAL: "position"}.get(person)
        return MisconductReport(
            league=self.config.league(get("league")).display,
            **{key: get(key) for key in (*MATCH_CARD, *OFFICIALS_CARD)},
            dismissed=person,
            name=get("name") if is_player else get("other_name") or "Not known",
            id_or_position=get(identity) if identity else "",
            team=get(f"{team}_team") if team in set(Team) else "",
            timing={"before": Timing.BEFORE, "after": Timing.AFTER}.get(timing, Timing.DURING),
            minute=int(d.answers["minute"]) if timing in _PLAYING else None,
            reason=SendOffReason(d.answers["reason"]),
            after_dismissal=[AfterDismissal(v) for v in d.answers["after_dismissal"]],
            narrative=self.narrative(d),
            prepared_by=self.config.referee.name,
        )

    def ready_description(self, d: Draft) -> str | None:
        """The template for the chosen reason, filled in; None when there is none or a detail is unknown."""
        template = self.templates.get(d.answers.get("reason"))  # type: ignore[arg-type]
        if template is None:
            return None
        side = self.known(d, "team")
        other = {"home": "away", "away": "home"}.get(str(side))
        values = {
            "team": self.known(d, f"{side}_team") if other else None,
            "opponent": self.known(d, f"{other}_team") if other else None,
            "minute": d.answers.get("minute") if BY_KEY["minute"].applies(self, d) else None,
            "contact": CONTACT.get(str(d.answers.get("contact"))),
        }
        needed = placeholders(template)
        if any(not values[name] for name in needed):
            return None
        return template.format(**{name: values[name] for name in needed})

    def narrative(self, d: Draft) -> str:
        def given(key: str) -> str:
            """An answer, unless a later change made its question irrelevant."""
            return str(d.answers.get(key, "")) if BY_KEY[key].applies(self, d) else ""

        parts = []
        if _is_player(self, d) and self.known(d, "jersey_number"):
            parts.append(f"Jersey number: {self.known(d, 'jersey_number')}.")
        if d.answers["timing"] == "half_time":
            parts.append("The incident happened at half-time.")
        if given("caution_1_minute"):
            first, second = (CAUTION_LABELS[CautionReason(given(f"caution_{n}_reason"))] for n in (1, 2))
            parts.append(f"First caution: minute {given('caution_1_minute')}, {first}. Second caution: {second}.")
        parts.append(given("description"))
        for key, title in (
            ("exact_words", "Exact words or gestures"),
            ("injury", "Injury"),
            ("view", "Referee's position and view"),
            ("after_details", "After the dismissal"),
            ("abuse", "Abuse or threat towards a match official"),
        ):
            if given(key):
                parts.append(f"{title}: {given(key)}")
        if given("injured") == "no":
            parts.append("No injury was reported.")
        if given("abandoned_minute"):
            parts.append(f"The match was abandoned in minute {given('abandoned_minute')}.")
        else:
            parts.append("The match was completed.")
        return "\n".join(parts)

    def routes(self, d: Draft) -> list[Route]:
        return self.config.routes(str(d.answers["league"]), official_abused=d.answers.get("abused") == "yes")


class DraftStore:
    """One JSON file per referee, so a restart loses nothing. Holds sheet content: keep it in the data folder."""

    def __init__(self, folder: Path):
        self._folder = folder

    def _path(self, user_id: int) -> Path:
        return self._folder / f"{user_id}.json"

    def load(self, user_id: int) -> Draft | None:
        try:
            return Draft.model_validate_json(self._path(user_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except ValidationError:  # written by an older version; the error would quote sheet content
            log.warning("ignored a saved draft that no longer fits")
            return None

    def save(self, user_id: int, draft: Draft) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        temporary = self._path(user_id).with_suffix(".tmp")
        temporary.write_text(draft.model_dump_json(), encoding="utf-8")
        temporary.replace(self._path(user_id))  # never leaves a half-written draft

    def delete(self, user_id: int) -> None:
        self._path(user_id).unlink(missing_ok=True)
