"""The question flow, without Telegram. All people are made up."""

import pytest

from referee_report_agent.conversation import (
    ANOTHER,
    BACK,
    DONE,
    EDIT,
    EDIT_FIELD,
    EDIT_MENU,
    OK,
    QUESTIONS,
    REVIEW,
    SKIP,
    USE,
    Draft,
    DraftStore,
    Interview,
)
from referee_report_agent.laws import CautionReason, SendOffReason
from referee_report_agent.leagues import LeagueConfig
from referee_report_agent.models import Caution, Confidence, Gamesheet, MatchDetails, Player, Reading, SendOff, Team
from referee_report_agent.narrative_templates import load_templates, parse_templates
from referee_report_agent.report import AfterDismissal, DismissedPerson, Timing

CONFIG = LeagueConfig.model_validate(
    {
        "referee": {"name": "Rita Referee", "email_cc": "rita@club.test"},
        "leagues": {
            "EDSA": {
                "display": "EDSA",
                "form": "asa_misconduct_2026",
                "to": ["discipline@edsa.test"],
                "deadline_hours": 48,
            }
        },
        "official_abuse": {"to": ["abuse@asa.test"], "deadline_hours": 72},
    }
)


def sure(value) -> Reading:
    return Reading(value=value, confidence=Confidence.HIGH)


def player(jersey, name=None, registration_id=None, team=Team.HOME) -> Player:
    return Player(team=team, jersey_number=sure(jersey), name=sure(name), registration_id=sure(registration_id))


def sheet(**changes) -> Gamesheet:
    """A sheet like a real one: the card entry has only a number, the name and ID are on the roster."""
    values = {
        "match": MatchDetails(
            date=sure("2026-06-08"),
            venue=sure("Testfield 3"),
            home_team=sure("Testers FC"),
            away_team=sure("Mockton United"),
        ),
        "players": [player("7", "Testy McTestface", "123456"), player("9", "Max Mustermann", "654321")],
        "send_offs": [SendOff(player=player("7"), minute=sure(63), reason=sure(SendOffReason.VIOLENT_CONDUCT))],
    }
    return Gamesheet(**{**values, **changes})


class Chat:
    """Answers prompts by key, the way a referee would."""

    def __init__(self, gamesheet: Gamesheet):
        self.interview, self.draft = Interview(CONFIG), Draft(sheet=gamesheet)

    @property
    def prompt(self):
        return self.interview.current(self.draft)

    def press(self, *values):
        for value in values:
            assert self.interview.press(self.draft, self.prompt.key, value) is None, (self.prompt, value)
        return self

    def write(self, text):
        assert self.interview.write(self.draft, text) is None
        return self

    def run(self, answers: dict, until=REVIEW):
        """Answer whatever is asked from `answers`; tuples are button taps, strings are typed."""
        asked = []
        while (key := self.prompt.key) != until:
            asked.append(key)
            answer = answers[key]
            self.press(*answer) if isinstance(answer, tuple) else self.write(answer)
        return asked


ANSWERS = {
    "league": ("EDSA",),
    "game_number": "1042",
    "age_group": "U15",
    "division": (SKIP,),
    "match_ok": (OK,),
    "person": ("s0",),
    "player_ok": (OK,),
    "timing": ("second_half",),
    "minute": (USE,),
    "reason": ("violent_conduct",),
    "description": "Player 7 struck an opponent in the face with a closed fist.",
    "injured": ("no",),
    "view": (SKIP,),
    "after_dismissal": ("left_without_incident", DONE),
    "abused": ("no",),
    "match_end": ("completed",),
    "officials_ok": (OK,),
}


def test_red_card_from_sheet_to_report():
    chat = Chat(sheet())
    asked = chat.run(ANSWERS)
    assert asked.count("after_dismissal") == 1 and "name" not in asked and "registration_id" not in asked
    report = chat.interview.report(chat.draft)
    assert (report.league, report.game_number, report.age_group, report.division) == ("EDSA", "1042", "U15", "")
    assert (report.name, report.id_or_position, report.team) == ("Testy McTestface", "123456", "Testers FC")
    assert (report.timing, report.minute, report.reason) == (Timing.DURING, 63, SendOffReason.VIOLENT_CONDUCT)
    assert report.after_dismissal == [AfterDismissal.LEFT_WITHOUT_INCIDENT]
    assert report.referee == report.prepared_by == "Rita Referee"
    assert report.narrative == (
        "Jersey number: 7.\nPlayer 7 struck an opponent in the face with a closed fist.\n"
        "No injury was reported.\nThe match was completed."
    )


def test_unreadable_id_is_asked_and_checked():
    unreadable = player("7", "Testy McTestface")
    chat = Chat(sheet(players=[unreadable]))
    chat.run(ANSWERS, until="registration_id")
    assert "letters, digits" in chat.interview.write(chat.draft, "12 34?")
    chat.write("123456")
    assert "123456" in chat.prompt.text and chat.prompt.key == "player_ok"


def test_card_shows_doubts_and_roster_conflicts():
    entry = Player(
        team=Team.HOME,
        jersey_number=sure("7"),
        name=Reading(value="Testy McTestface", confidence=Confidence.MEDIUM),
        registration_id=sure("123450"),
    )
    chat = Chat(sheet(send_offs=[SendOff(player=entry)]))
    chat.run(ANSWERS, until="player_ok")
    assert "Name: Testy McTestface ❓" in chat.prompt.text
    assert "roster shows a different registration id for this number: 123456" in chat.prompt.text


def test_correcting_the_jersey_number_looks_up_the_other_player():
    chat = Chat(sheet())
    chat.run(ANSWERS, until="player_ok")
    chat.press(f"{EDIT_FIELD}jersey_number").write("#9")
    assert chat.prompt.key == "player_ok"
    assert "Max Mustermann" in chat.prompt.text and "654321" in chat.prompt.text


def test_player_not_on_the_card_list():
    chat = Chat(sheet(send_offs=[]))
    assert chat.run({**ANSWERS, "person": ("player",), "team": ("home",), "jersey_number": "9", "minute": "12"})
    report = chat.interview.report(chat.draft)
    assert (report.name, report.id_or_position, report.minute) == ("Max Mustermann", "654321", 12)


def test_team_official():
    answers = {
        **ANSWERS,
        "person": ("team_official",),
        "team": ("away",),
        "other_name": "Carl Coach",
        "position": "Head coach",
        "timing": ("half_time",),
        "reason": ("offensive_language_or_actions",),
        "exact_words": '"You are a disgrace"',
        "after_dismissal": ("kept_disputing", "further_misconduct", DONE),
        "after_details": "Kicked a water bottle.",
        "abused": ("yes",),
        "abuse": "Threatened AR1.",
    }
    chat = Chat(sheet())
    asked = chat.run(answers)
    assert "minute" not in asked and "injured" not in asked and "player_ok" not in asked
    report = chat.interview.report(chat.draft)
    assert (report.dismissed, report.name, report.id_or_position) == (
        DismissedPerson.TEAM_OFFICIAL,
        "Carl Coach",
        "Head coach",
    )
    assert report.team == "Mockton United" and report.minute is None
    assert 'Exact words or gestures: "You are a disgrace"' in report.narrative
    assert "half-time" in report.narrative and "Jersey" not in report.narrative
    assert [r.to[0] for r in chat.interview.routes(chat.draft)] == ["discipline@edsa.test", "abuse@asa.test"]
    chat.press(EDIT)
    assert "Team" in dict(chat.prompt.buttons)  # a non-player's team is on no card


@pytest.mark.parametrize("abused", ["no", "yes"])
def test_test_recipient_replaces_everyone(abused):
    chat = Chat(sheet())
    chat.interview = Interview(CONFIG.model_copy(update={"test_recipient": "me@mail.test"}))
    chat.run({**ANSWERS, "abused": (abused,), "abuse": "Threatened AR1 after the match."})
    [route] = chat.interview.routes(chat.draft)
    assert (route.to, route.cc, route.deadline_hours) == (["me@mail.test"], [], 48)
    assert "Test mode" in "".join(chat.interview.recipients(chat.draft))


def test_second_caution_uses_the_cautions_on_the_sheet():
    cautions = [
        Caution(player=player("7"), minute=sure(minute), reason=sure(CautionReason.DISSENT)) for minute in (63, 20)
    ]
    chat = Chat(sheet(cautions=cautions))
    chat.run({**ANSWERS})
    assert "two cautions" in chat.prompt.text  # but the referee chose violent conduct
    chat.press(EDIT, f"{EDIT_FIELD}reason", "second_caution")
    chat.run({"caution_1_minute": (USE,), "caution_1_reason": ("dissent",), "caution_2_reason": ("dissent",)})
    assert "two cautions" not in chat.prompt.text
    narrative = chat.interview.report(chat.draft).narrative
    assert "First caution: minute 20, Dissent by word or action." in narrative
    assert "injury" not in narrative  # that question no longer applies


def test_editing_the_person_asks_about_the_new_one():
    chat = Chat(sheet())
    chat.run(ANSWERS)
    chat.press(EDIT, f"{EDIT_FIELD}person", "spectator")
    asked = chat.run({**ANSWERS, "team": ("none",), "other_name": (SKIP,)})
    assert asked == ["team", "other_name", "reason", "injured", "view"] or asked == ["team", "other_name", "reason"]
    report = chat.interview.report(chat.draft)
    assert (report.name, report.team, report.id_or_position) == ("Not known", "", "")


def test_edit_can_be_abandoned():
    chat = Chat(sheet())
    chat.run(ANSWERS)
    before = dict(chat.draft.answers)
    chat.press(EDIT, f"{EDIT_FIELD}after_dismissal", "kept_disputing", BACK)
    assert chat.prompt.key == REVIEW and chat.draft.answers == before and not chat.draft.picked
    chat.press(EDIT)
    assert chat.prompt.key == EDIT_MENU
    chat.press(BACK)
    assert chat.prompt.key == REVIEW


def test_another_dismissal_keeps_the_match_but_not_the_person():
    chat = Chat(sheet())
    chat.run(ANSWERS)
    chat.draft.approved = True
    chat.press(ANOTHER)
    asked = chat.run({**ANSWERS, "person": ("player",), "team": ("home",), "jersey_number": "9", "minute": "80"})
    assert asked[0] == "person" and not {"league", "match_ok", "officials_ok", "match_end"} & set(asked)
    assert chat.interview.report(chat.draft).name == "Max Mustermann"


def test_left_without_incident_excludes_the_others():
    chat = Chat(sheet())
    chat.run(ANSWERS, until="after_dismissal")
    assert chat.interview.press(chat.draft, "after_dismissal", DONE) == "Tap at least one answer first."
    chat.press("left_without_incident", "kept_disputing")
    assert chat.draft.picked == ["kept_disputing"]
    chat.press("left_without_incident")
    assert chat.draft.picked == ["left_without_incident"]


def test_old_and_invented_buttons_are_refused():
    chat = Chat(sheet())
    assert chat.interview.press(chat.draft, "reason", "violent_conduct") == "That question is already answered."
    assert chat.interview.press(chat.draft, "league", "NOPE")
    assert chat.draft.answers == {}


@pytest.mark.parametrize(("text", "accepted"), [("63", True), ("90+2", False), ("151", False), ("²", False)])
def test_minute_format(text, accepted):
    chat = Chat(sheet())
    chat.run(ANSWERS, until="minute")
    assert (chat.interview.write(chat.draft, text) is None) is accepted


def test_characters_the_form_cannot_show():
    chat = Chat(sheet(players=[player("7", "Testy Kowałski", "123456")]))
    chat.run(ANSWERS, until="description")
    assert "😀" in chat.interview.write(chat.draft, "He struck an opponent in the face 😀.")
    chat.run({**ANSWERS, "description": "Il a frappé son adversaire au visage – “volontairement”."})
    assert "question mark: ł" in chat.prompt.text  # read off the sheet, so the referee decides


def test_coming_back_at_the_end_needs_details():
    chat = Chat(sheet())
    asked = chat.run({**ANSWERS, "after_dismissal": ("returned_at_end", DONE), "after_details": "Shouted at AR2."})
    assert "after_details" in asked


def test_typing_where_a_button_is_needed():
    chat = Chat(sheet())
    assert "use the buttons" in chat.interview.write(chat.draft, "EDSA")


def test_button_data_fits_telegrams_64_bytes():
    chat = Chat(sheet())
    values = {}
    for question in QUESTIONS:
        values[question.key] = [SKIP, USE, OK, DONE, *(f"{EDIT_FIELD}{key}" for key in question.card)]
        if question.options:
            values[question.key] += [value for value, _ in question.options(chat.interview, chat.draft)]
    values[EDIT_MENU] = [f"{EDIT_FIELD}{question.key}" for question in QUESTIONS]
    longest = max((f"d:abcdef:{key}:{value}" for key, vs in values.items() for value in vs), key=len)
    assert len(longest.encode()) <= 64, longest


def test_draft_survives_a_restart(tmp_path):
    chat, store = Chat(sheet()), DraftStore(tmp_path / "drafts")
    assert store.load(1) is None
    chat.run(ANSWERS, until="reason")
    store.save(1, chat.draft)
    chat.draft = DraftStore(tmp_path / "drafts").load(1)
    chat.run(ANSWERS)
    assert chat.interview.report(chat.draft).name == "Testy McTestface"
    store.delete(1)
    store.delete(1)
    assert store.load(1) is None


def test_unusable_draft_is_ignored(tmp_path):
    (tmp_path / "1.json").write_text('{"answers": 5}', encoding="utf-8")
    assert DraftStore(tmp_path).load(1) is None


def test_a_draft_saved_before_the_witness_question_was_removed():
    """That question asked for a statement from another official; old drafts may still be editing it."""
    interview, draft = Interview(CONFIG), Draft(sheet=sheet())
    draft.editing = "witness"
    draft.answers["witness"] = "AR1 saw it."
    assert interview.current(draft).key != "witness"
    assert draft.editing is None
    assert interview.press(draft, REVIEW, EDIT_FIELD + "witness")  # an old button is refused, not a crash
    assert draft.editing is None


# --- ready-made descriptions ---

BOARDING = {**ANSWERS, "reason": ("boarding",), "contact": ("reckless",)}


def test_boarding_offers_the_ready_made_description():
    chat = Chat(sheet())  # the real config/narrative_templates.yaml
    asked = chat.run(BOARDING, until="description")
    assert asked[-1] == "contact"
    prompt = chat.prompt
    assert ("✅ Use this text", USE) in prompt.buttons
    assert "A player from Testers FC attempted to challenge" in prompt.text
    assert "the contact was deemed reckless" in prompt.text
    assert "direct free kick in favour of Mockton United." in prompt.text
    chat.press(USE)
    chat.run(BOARDING)
    narrative = chat.interview.report(chat.draft).narrative
    assert "The Testers FC player was shown a red card and sent off for boarding." in narrative
    assert "{" not in narrative


def test_the_referee_can_type_their_own_instead():
    chat = Chat(sheet())
    chat.run(BOARDING, until="description")
    chat.write("The away player was pushed into the boards from behind, with force, near the bench.")
    chat.run(BOARDING)
    assert "pushed into the boards" in chat.interview.report(chat.draft).narrative


def test_no_template_for_this_reason_means_no_button():
    chat = Chat(sheet())
    chat.run(ANSWERS, until="description")
    assert chat.prompt.buttons == [] and "Ready-made" not in chat.prompt.text


def test_away_player_and_minute_placeholder():
    templates = {SendOffReason.VIOLENT_CONDUCT: "In minute {minute}, a {team} player struck a {opponent} player."}
    away_card = SendOff(player=player("9", team=Team.AWAY), minute=sure(63), reason=sure(SendOffReason.VIOLENT_CONDUCT))
    chat = Chat(sheet(send_offs=[away_card], players=[player("9", "Max Mustermann", "654321", team=Team.AWAY)]))
    chat.interview = Interview(CONFIG, templates=templates)
    chat.run(ANSWERS, until="description")
    assert "In minute 63, a Mockton United player struck a Testers FC player." in chat.prompt.text


def test_template_is_not_offered_when_a_detail_is_unknown():
    templates = {SendOffReason.VIOLENT_CONDUCT: "In minute {minute}, a {team} player struck someone."}
    chat = Chat(sheet())
    chat.interview = Interview(CONFIG, templates=templates)
    chat.run({**ANSWERS, "timing": ("half_time",)}, until="description")  # no minute at half-time
    assert chat.prompt.buttons == []


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        ({"bording": "text"}, "unknown reason 'bording'"),
        ({"boarding": "A {team} player and {referee}."}, "allowed are"),
        ({"boarding": "A {team player."}, "stray brace"),
        ({"boarding": "  "}, "is empty"),
    ],
)
def test_mistakes_in_the_templates_file_are_explained(data, problem):
    with pytest.raises(ValueError, match=problem):
        parse_templates(data)


def test_the_real_templates_file_is_valid():
    assert SendOffReason.BOARDING in load_templates()
