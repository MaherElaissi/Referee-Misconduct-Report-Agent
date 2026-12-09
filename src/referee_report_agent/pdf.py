"""Fill and flatten the ASA misconduct PDF from a confirmed report (tasks T21, T22).

Field names come from docs/asa-pdf-fields.md (2026 form). pypdf fills the fields and draws their appearance;
PDFium (pypdfium2, the engine in Chrome) flattens, because pypdf's own flatten misplaces checkboxes on this form.
AGPL libraries such as PyMuPDF are avoided on purpose.
"""

from io import BytesIO
from pathlib import Path

import pypdfium2
import pypdfium2.raw as pdfium_c
from pypdf import PdfReader, PdfWriter
from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS  # Adobe AFM widths; pypdf pinned <8

from .laws import SEND_OFF_PDF_CHECKBOX
from .report import AfterDismissal, DismissedPerson, MisconductReport, Timing

CHECKED = "/Yes"
NARRATIVE_FIELD = "Text1"
NARRATIVE_SIZES = (12, 11.5, 11, 10.5, 10, 9.5, 9, 8.5, 8)  # form size first; below 8 is hard to read printed
NARRATIVE_PADDING = 6  # pt of the field's width pypdf keeps clear (border + inset), plus a little slack
_HELVETICA = CORE_FONT_METRICS["Helvetica"]
_LEADING = (_HELVETICA.font_descriptor.bbox[3] - _HELVETICA.font_descriptor.bbox[1]) / 1000  # pypdf's line spacing


class NarrativeTooLong(ValueError):
    """The narrative does not fit the form's box even at the smallest font size (continuation page: T23)."""


DISMISSED_CHECKBOX = {
    DismissedPerson.PLAYER: "Check Box1",
    DismissedPerson.TEAM_OFFICIAL: "Check Box2",
    DismissedPerson.SPECTATOR: "Check Box3",
}
TIMING_CHECKBOX = {
    Timing.BEFORE: "Check Box4",
    Timing.AFTER: "Check Box5",
    Timing.DURING: "Check Box6",
}
AFTER_DISMISSAL_CHECKBOX = {
    AfterDismissal.LEFT_WITHOUT_INCIDENT: "Check Box16",
    AfterDismissal.KEPT_DISPUTING: "Check Box17",
    AfterDismissal.FURTHER_MISCONDUCT: "Check Box18",
    AfterDismissal.RETURNED_AT_END: "Check Box19",
}


def text_fields(report: MisconductReport) -> dict[str, str]:
    """PDF text field name -> value."""
    league = " ".join(
        part for part in (report.league, f"Game #{report.game_number}" if report.game_number else "") if part
    )
    return {
        "League": league,
        "Age Group": report.age_group,
        "Division": report.division,
        "Date": report.match_date,
        "Start Time": report.start_time,
        "End Time": report.end_time,
        "Venue": report.venue,
        "Home": report.home_team,
        "Away": report.away_team,
        "Name": report.name,
        "ID  or Position Title": report.id_or_position,  # two spaces, as in the form
        "Team affiliation": report.team,
        "minutes into the game and was as follows": "" if report.minute is None else str(report.minute),
        "undefined": report.team_defending_left,
        "Team Defending This Side": report.team_defending_right,
        "Referees Name Print": report.referee,
        "Name of official who prepared report": report.prepared_by,
        "Date_2": report.report_date.isoformat(),
        "Assistant Referee 1 Print": report.assistant_referee_1,
        "Assistant Referee 2 Print": report.assistant_referee_2,
        "4th Official Print": report.fourth_official,
    }


def checked_boxes(report: MisconductReport) -> set[str]:
    """Names of the checkboxes to tick; every other checkbox stays off."""
    boxes = {
        DISMISSED_CHECKBOX[report.dismissed],
        TIMING_CHECKBOX[report.timing],
        SEND_OFF_PDF_CHECKBOX[report.reason],
    }
    boxes.update(AFTER_DISMISSAL_CHECKBOX[item] for item in report.after_dismissal)
    return boxes


def fill(report: MisconductReport, form: Path, *, flatten: bool = True) -> bytes:
    """Return the filled PDF. Flattened by default so the league cannot edit it and every viewer shows it."""
    writer = PdfWriter(clone_from=PdfReader(form))
    values: dict[str, str | tuple[str, str, float]] = {k: v for k, v in text_fields(report).items() if v}
    width, height = _field_size(writer, NARRATIVE_FIELD)
    values[NARRATIVE_FIELD] = fit_narrative(report.narrative, width - NARRATIVE_PADDING, height)
    for box in checked_boxes(report):
        values[box] = CHECKED
    _check_names(writer, values)
    writer.set_need_appearances_writer(False)  # we draw appearances; viewers must not redraw them differently
    writer.update_page_form_field_values(None, values, auto_regenerate=False)
    out = BytesIO()
    writer.write(out)
    return _flatten(out.getvalue()) if flatten else out.getvalue()


def _flatten(data: bytes) -> bytes:
    """Burn every field into the page so the PDF looks the same everywhere and cannot be edited."""
    pdf = pypdfium2.PdfDocument(data)
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            result = pdfium_c.FPDFPage_Flatten(page.raw, pdfium_c.FLAT_NORMALDISPLAY)
            if result == pdfium_c.FLATTEN_FAIL:
                raise RuntimeError(f"PDFium could not flatten page {index + 1}")
            page.close()
        out = BytesIO()
        pdf.save(out)
        return out.getvalue()
    finally:
        pdf.close()


def fit_narrative(text: str, width: float, height: float) -> tuple[str, str, float]:
    """Wrap the narrative to the box, shrinking the font until it fits. Returns (text, font, size) for pypdf."""
    for size in NARRATIVE_SIZES:
        lines = wrap(text, width, size)
        if size + (len(lines) - 1) * _LEADING * size <= height:
            return "\n".join(lines), "/Helv", size
    raise NarrativeTooLong(f"narrative needs {len(lines)} lines at {size} pt; the box holds fewer")


def wrap(text: str, width: float, size: float) -> list[str]:
    """Break text into lines no wider than `width` points in Helvetica at `size`; keeps the writer's line breaks."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            while _text_width(word, size) > width:  # a word longer than the line: split it
                cut = max(1, next(i for i in range(len(word), 0, -1) if _text_width(word[:i], size) <= width))
                if line:
                    lines.append(line)
                    line = ""
                lines.append(word[:cut])
                word = word[cut:]
            candidate = f"{line} {word}" if line else word
            if line and _text_width(candidate, size) > width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return lines


def _text_width(text: str, size: float) -> float:
    widths = _HELVETICA.character_widths
    return sum(widths.get(char, widths["default"]) for char in text) * size / 1000


def _field_size(writer: PdfWriter, name: str) -> tuple[float, float]:
    for page in writer.pages:
        for annot in page.get("/Annots") or []:
            widget = annot.get_object()
            if widget.get("/T") == name:
                x0, y0, x1, y1 = (float(v) for v in widget["/Rect"])
                return abs(x1 - x0), abs(y1 - y0)
    raise ValueError(f"form has no field named {name!r}")


def _check_names(writer: PdfWriter, values: dict) -> None:
    """Fail loudly if the form changed and a field we fill no longer exists."""
    known = set(writer.get_fields() or {})
    missing = sorted(set(values) - known)
    if missing:
        raise ValueError(f"form has no fields named {missing}; was the PDF replaced with another version?")
