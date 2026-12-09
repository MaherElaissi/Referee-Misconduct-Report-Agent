import pytest
from pydantic import ValidationError

from referee_report_agent.laws import (
    CAUTION_LABELS,
    SEND_OFF_LABELS,
    SEND_OFF_PDF_CHECKBOX,
    CautionReason,
    SendOffReason,
)
from referee_report_agent.models import Confidence, Gamesheet, Reading, Source

# Shape of the JSON the vision model is asked to return.
AI_JSON = {
    "match": {
        "game_number": {"value": "1042", "confidence": "high"},
        "home_team": {"value": "Edmonton Strikers U15", "confidence": "high"},
        "away_team": {"value": "Sherwood Park FC U15", "confidence": "medium"},
    },
    "send_offs": [
        {
            "player": {
                "team": "away",
                "jersey_number": {"value": "7", "confidence": "high"},
                "name": {"value": "Test Player", "confidence": "high"},
                "registration_id": {"illegible": True},
            },
            "minute": {"value": 63, "confidence": "high"},
            "reason": {"value": "second_caution", "confidence": "high"},
        }
    ],
}


def test_parses_ai_output():
    sheet = Gamesheet.model_validate(AI_JSON)
    send_off = sheet.send_offs[0]
    assert send_off.reason.value is SendOffReason.SECOND_CAUTION
    assert send_off.minute.value == 63
    assert send_off.player.registration_id.value is None


def test_illegible_reading_cannot_carry_a_guess():
    with pytest.raises(ValidationError, match="illegible"):
        Reading[str](value="12345", illegible=True)


def test_unknown_reason_is_rejected():
    with pytest.raises(ValidationError):
        Gamesheet.model_validate({"send_offs": [{"player": {"team": "home"}, "reason": {"value": "bad_attitude"}}]})


def test_doubtful_lists_what_the_referee_must_answer():
    doubtful = Gamesheet.model_validate(AI_JSON).doubtful()
    assert "send_offs[0].player.registration_id" in doubtful  # illegible
    assert "match.away_team" in doubtful  # medium confidence
    assert "match.venue" in doubtful  # not read at all
    assert "match.home_team" not in doubtful  # high confidence
    assert "send_offs[0].reason" not in doubtful


def test_referee_answer_settles_a_reading():
    sheet = Gamesheet.model_validate(AI_JSON)
    sheet.send_offs[0].player.registration_id = Reading[str].from_referee("AB123456")
    reading = sheet.send_offs[0].player.registration_id
    assert reading.source is Source.REFEREE and reading.confidence is Confidence.HIGH
    assert "send_offs[0].player.registration_id" not in sheet.doubtful()


def test_json_schema_can_be_generated_for_the_model():
    schema = Gamesheet.model_json_schema()
    assert "send_offs" in schema["properties"]


def test_every_reason_has_a_label_and_every_send_off_a_pdf_checkbox():
    assert set(SEND_OFF_LABELS) == set(SendOffReason)
    assert set(CAUTION_LABELS) == set(CautionReason)
    assert set(SEND_OFF_PDF_CHECKBOX) == set(SendOffReason)
    assert len(set(SEND_OFF_PDF_CHECKBOX.values())) == len(SendOffReason)


def test_pdf_checkboxes_exist_in_the_form_field_map():
    from pathlib import Path

    field_map = (Path(__file__).resolve().parents[1] / "docs" / "asa-pdf-fields.md").read_text(encoding="utf-8")
    for name in SEND_OFF_PDF_CHECKBOX.values():
        assert f"`{name}`" in field_map
