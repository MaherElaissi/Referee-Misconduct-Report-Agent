from io import BytesIO
from pathlib import Path

import pytest
from pydantic import ValidationError
from pypdf import PdfReader, PdfWriter

from referee_report_agent.laws import SEND_OFF_PDF_CHECKBOX, SendOffReason
from referee_report_agent.pdf import (
    NarrativeTooLong,
    _text_width,
    checked_boxes,
    fill,
    fit_narrative,
    text_fields,
    wrap,
)
from referee_report_agent.report import MisconductReport

FORM = Path(__file__).resolve().parents[1] / "forms" / "asa_misconduct_2026.pdf"
needs_form = pytest.mark.skipif(not FORM.exists(), reason="ASA form PDF is not committed; put it in forms/")

ALL_CHECKBOXES = {f"Check Box{i}" for i in range(1, 20)}


def report(**changes) -> MisconductReport:
    values = dict(
        league="EDSA",
        game_number="1042",
        match_date="2026-06-08",
        home_team="Test Home FC",
        away_team="Test Away FC",
        dismissed="player",
        name="Test Player",
        id_or_position="AB123456",
        team="Test Away FC",
        timing="during",
        minute=63,
        reason="second_caution",
        after_dismissal=["kept_disputing"],
        narrative="Second caution for dissent after an earlier caution for a reckless tackle.",
        referee="Test Referee",
        prepared_by="Test Referee",
    )
    return MisconductReport(**(values | changes))


# --- mapping (no PDF needed) ---


def test_text_fields_carry_the_report():
    fields = text_fields(report())
    assert fields["League"] == "EDSA Game #1042"
    assert fields["ID  or Position Title"] == "AB123456"
    assert fields["minutes into the game and was as follows"] == "63"


def test_exactly_one_box_per_group_is_ticked():
    assert checked_boxes(report()) == {"Check Box1", "Check Box6", "Check Box13", "Check Box17"}


@pytest.mark.parametrize("reason", list(SendOffReason))
def test_each_reason_ticks_its_own_box(reason):
    dismissed = "team_official" if reason is SendOffReason.OTHER_TEAM_OFFICIAL_OFFENCE else "player"
    assert SEND_OFF_PDF_CHECKBOX[reason] in checked_boxes(report(reason=reason, dismissed=dismissed))


def test_report_rejects_inconsistent_answers():
    with pytest.raises(ValidationError, match="minute"):
        report(timing="after")  # minute 63 kept from the defaults
    with pytest.raises(ValidationError, match="team-official"):
        report(reason="other_team_official_offence")
    with pytest.raises(ValidationError, match="left without incident"):
        report(after_dismissal=["left_without_incident", "kept_disputing"])


# --- narrative fitting ---


def test_wrap_keeps_lines_within_width_and_keeps_paragraphs():
    text = "word " * 200 + "\n\nsecond paragraph"
    lines = wrap(text, 300, 10)
    assert all(_text_width(line, 10) <= 300 for line in lines)
    assert lines[-2:] == ["", "second paragraph"]
    assert " ".join(lines).split() == text.split()


def test_wrap_splits_a_word_longer_than_the_line():
    lines = wrap("x" * 500, 100, 10)
    assert len(lines) > 1 and all(_text_width(line, 10) <= 100 for line in lines)


def test_short_narrative_keeps_the_forms_font_size():
    assert fit_narrative("Short.", 542, 266)[2] == 12


def test_long_narrative_shrinks_then_fails():
    medium = "The player kicked the opponent. " * 60
    assert 8 <= fit_narrative(medium, 542, 266)[2] < 12
    with pytest.raises(NarrativeTooLong):
        fit_narrative("The player kicked the opponent. " * 400, 542, 266)


# --- the real form ---


@needs_form
def test_unflattened_fill_reads_back():
    fields = PdfReader(BytesIO(fill(report(), FORM, flatten=False))).get_fields()
    assert fields["Name"]["/V"] == "Test Player"
    assert fields["Away"]["/V"] == "Test Away FC"
    assert "reckless tackle" in fields["Text1"]["/V"]
    ticked = {name for name in ALL_CHECKBOXES if fields[name].get("/V") == "/Yes"}
    assert ticked == checked_boxes(report())


@needs_form
def test_flattened_pdf_has_no_fields_and_shows_the_text():
    reader = PdfReader(BytesIO(fill(report(), FORM)))
    assert not reader.get_fields()
    assert all(not page.get("/Annots") for page in reader.pages)
    text = "".join(page.extract_text() for page in reader.pages)
    for value in ("Test Player", "AB123456", "EDSA Game #1042", "reckless tackle"):
        assert value in text


@needs_form
def test_too_long_narrative_is_refused():
    with pytest.raises(NarrativeTooLong):
        fill(report(narrative="The player kicked the opponent. " * 400), FORM)


def test_a_different_form_is_refused(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    other = tmp_path / "other.pdf"
    writer.write(other)
    with pytest.raises(ValueError, match="no field"):
        fill(report(), other)
