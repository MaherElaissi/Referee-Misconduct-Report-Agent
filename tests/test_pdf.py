import logging
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError
from pypdf import PdfReader, PdfWriter

from referee_report_agent.laws import SEND_OFF_PDF_CHECKBOX, SendOffReason
from referee_report_agent.pdf import (
    MAX_CONTINUATION_PAGES,
    OVERFLOW_SIZE,
    NarrativeTooLong,
    _text_width,
    checked_boxes,
    fill,
    layout_narrative,
    preview,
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


SENTENCE = "The player kicked the opponent. "


def test_short_narrative_keeps_the_forms_font_size():
    box, overflow = layout_narrative("Short.", 542, 266)
    assert box[2] == 12 and overflow == []


def test_medium_narrative_shrinks_but_stays_in_the_box():
    box, overflow = layout_narrative(SENTENCE * 60, 542, 266)
    assert 8 <= box[2] < 12 and overflow == []


def test_long_narrative_overflows_with_a_note_and_loses_nothing():
    text = SENTENCE * 200
    (box_text, _, size), overflow = layout_narrative(text, 542, 266, first_page=3)
    assert size == OVERFLOW_SIZE
    assert box_text.endswith("(continued on page 3)")
    assert overflow
    kept = box_text.removesuffix("(continued on page 3)")
    assert " ".join([kept, *overflow]).split() == text.split()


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
def test_long_narrative_adds_continuation_pages_that_identify_the_report():
    reader = PdfReader(BytesIO(fill(report(narrative=SENTENCE * 400), FORM)))
    assert len(reader.pages) > 2
    page3 = reader.pages[2].extract_text()
    assert "narrative continued (page 3 of" in page3
    assert "EDSA Game #1042" in page3 and "Test Player (AB123456)" in page3
    assert "continued on page 3" in reader.pages[1].extract_text()


@needs_form
def test_special_characters_survive_on_continuation_pages():
    narrative = SENTENCE * 300 + "He said “that’s (very) unfair” \\ twice."
    reader = PdfReader(BytesIO(fill(report(narrative=narrative), FORM)))
    assert "“that’s (very) unfair” \\ twice." in " ".join(reader.pages[-1].extract_text().split())


@needs_form
def test_absurdly_long_narrative_is_refused():
    with pytest.raises(NarrativeTooLong, match=str(MAX_CONTINUATION_PAGES)):
        fill(report(narrative=SENTENCE * 5000), FORM)


@needs_form
def test_preview_renders_each_page_as_png():
    pngs = preview(fill(report(), FORM), width=600)
    assert len(pngs) == 2
    for png in pngs:
        assert png.startswith(b"\x89PNG")
        image = Image.open(BytesIO(png))
        assert image.width == 600 and image.height > image.width


def test_a_different_form_is_refused(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    other = tmp_path / "other.pdf"
    writer.write(other)
    with pytest.raises(ValueError, match="no field"):
        fill(report(), other)


def test_pdf_library_never_logs_the_narrative():
    assert not logging.getLogger("pypdf.generic").isEnabledFor(logging.WARNING)
