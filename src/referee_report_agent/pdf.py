"""Fill and flatten the ASA misconduct PDF from a confirmed report (tasks T21-T24).

Field names come from docs/asa-pdf-fields.md (2026 form). pypdf fills the fields and draws their appearance;
PDFium (pypdfium2, the engine in Chrome) flattens, because pypdf's own flatten misplaces checkboxes on this form.
AGPL libraries such as PyMuPDF are avoided on purpose.
"""

import logging
from io import BytesIO
from pathlib import Path

import pypdfium2
import pypdfium2.raw as pdfium_c
from pypdf import PdfReader, PdfWriter
from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS  # Adobe AFM widths; pypdf pinned <8
from pypdf.generic import ContentStream, DictionaryObject, NameObject

from .laws import SEND_OFF_PDF_CHECKBOX
from .report import AfterDismissal, DismissedPerson, MisconductReport, Timing

logging.getLogger("pypdf").setLevel(logging.ERROR)  # its warnings quote the text, which must not be logged

CHECKED = "/Yes"
NARRATIVE_FIELD = "Text1"
NARRATIVE_SIZES = (12, 11.5, 11, 10.5, 10, 9.5, 9, 8.5, 8)  # form size first; below 8 is hard to read printed
NARRATIVE_PADDING = 6  # pt of the field's width pypdf keeps clear (border + inset), plus a little slack
_HELVETICA = CORE_FONT_METRICS["Helvetica"]
_LEADING = (_HELVETICA.font_descriptor.bbox[3] - _HELVETICA.font_descriptor.bbox[1]) / 1000  # pypdf's line spacing


OVERFLOW_SIZE = 10  # font size for the box and continuation pages when the narrative does not fit
MAX_CONTINUATION_PAGES = 3
PAGE_WIDTH, PAGE_HEIGHT = 612, 792  # US Letter, like the form
PREVIEW_WIDTH = 1240  # px; sharp on a phone, well under Telegram's photo limits


class NarrativeTooLong(ValueError):
    """The narrative needs more continuation pages than MAX_CONTINUATION_PAGES."""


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


def unprintable(text: str) -> str:
    """The characters the form's font does not have, such as emoji or ł. They would come out as "?"."""
    return "".join(dict.fromkeys(c for c in text if c not in "\n\t" and not c.encode("cp1252", "ignore")))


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
    form_pages = len(writer.pages)
    values: dict[str, str | tuple[str, str, float]] = {k: v for k, v in text_fields(report).items() if v}
    width, height = _field_size(writer, NARRATIVE_FIELD)
    box, overflow = layout_narrative(report.narrative, width - NARRATIVE_PADDING, height, first_page=form_pages + 1)
    values[NARRATIVE_FIELD] = box
    for box_name in checked_boxes(report):
        values[box_name] = CHECKED
    _check_names(writer, values)
    writer.set_need_appearances_writer(False)  # we draw appearances; viewers must not redraw them differently
    writer.update_page_form_field_values(None, values, auto_regenerate=False)
    pages = _paginate(overflow)
    for index, lines in enumerate(pages):
        page_number = form_pages + 1 + index
        _add_continuation_page(writer, report, lines, page_number, form_pages + len(pages))
    out = BytesIO()
    writer.write(out)
    return _flatten(out.getvalue()) if flatten else out.getvalue()


def preview(pdf: bytes, *, width: int = PREVIEW_WIDTH) -> list[bytes]:
    """Render every page as a PNG, for the review screen in Telegram (T24)."""
    document = pypdfium2.PdfDocument(pdf)
    try:
        images = []
        for index in range(len(document)):
            page = document[index]
            bitmap = page.render(scale=width / page.get_width())
            out = BytesIO()
            bitmap.to_pil().convert("RGB").save(out, "PNG", optimize=True)
            images.append(out.getvalue())
            page.close()
        return images
    finally:
        document.close()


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


def layout_narrative(
    text: str, width: float, height: float, *, first_page: int = 3
) -> tuple[tuple[str, str, float], list[str]]:
    """Fit the narrative into the form's box.

    Returns the box value (text, font, size) for pypdf and the lines left over for continuation pages. The font
    shrinks from the form's 12 pt down to 8 pt first; if that is not enough, the box is set at 10 pt, ends with
    a "continued" note, and the rest overflows.
    """
    for size in NARRATIVE_SIZES:
        lines = wrap(text, width, size)
        if len(lines) <= _lines_that_fit(height, size):
            return ("\n".join(lines), "/Helv", size), []
    lines = wrap(text, width, OVERFLOW_SIZE)
    keep = _lines_that_fit(height, OVERFLOW_SIZE) - 1  # one line for the note
    note = f"(continued on page {first_page})"
    return ("\n".join([*lines[:keep], note]), "/Helv", OVERFLOW_SIZE), _strip_blank_edges(lines[keep:])


def _lines_that_fit(height: float, size: float) -> int:
    return int((height - size) // (_LEADING * size)) + 1


def _strip_blank_edges(lines: list[str]) -> list[str]:
    while lines and not lines[0]:
        lines = lines[1:]
    return lines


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


# --- continuation pages (T23) ---

_MARGIN_X = 35  # matches the form's narrative box, so overflow lines keep the same width
_TOP = PAGE_HEIGHT - 42
_BODY_TOP = _TOP - 46
_BOTTOM = 40
_BODY_LINES = int((_BODY_TOP - _BOTTOM) // (_LEADING * OVERFLOW_SIZE)) + 1


def _paginate(lines: list[str]) -> list[list[str]]:
    pages = [lines[i : i + _BODY_LINES] for i in range(0, len(lines), _BODY_LINES)]
    if len(pages) > MAX_CONTINUATION_PAGES:
        raise NarrativeTooLong(
            f"narrative needs {len(pages)} continuation pages; the limit is {MAX_CONTINUATION_PAGES}. Shorten it."
        )
    return pages


def _add_continuation_page(writer: PdfWriter, report: MisconductReport, lines: list[str], page: int, total: int):
    """A plain page that repeats who/which game, so it can be matched to its report if it gets separated."""
    game = text_fields(report)["League"]
    subject = report.name + (f" ({report.id_or_position})" if report.id_or_position else "")
    header = f"{game}   {report.match_date}   {report.home_team} vs {report.away_team}   Dismissed: {subject}"
    title = f"Misconduct Report - narrative continued (page {page} of {total})"
    leading = _LEADING * OVERFLOW_SIZE
    ops = [
        f"BT /F2 12 Tf {_MARGIN_X} {_TOP} Td ({_pdf_text(title)}) Tj ET",
        f"BT /F1 9 Tf {_MARGIN_X} {_TOP - 16} Td ({_pdf_text(header)}) Tj ET",
        f"0.5 w {_MARGIN_X} {_TOP - 26} m {PAGE_WIDTH - _MARGIN_X} {_TOP - 26} l S",
        f"BT /F1 {OVERFLOW_SIZE} Tf {leading:.2f} TL {_MARGIN_X} {_BODY_TOP} Td",
        *(f"({_pdf_text(line)}) Tj T*" for line in lines),
        "ET",
    ]
    new_page = writer.add_blank_page(PAGE_WIDTH, PAGE_HEIGHT)
    new_page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): _font("Helvetica"), NameObject("/F2"): _font("Helvetica-Bold")}
            )
        }
    )
    content = ContentStream(None, writer)
    content.set_data("\n".join(ops).encode("latin-1"))
    new_page.replace_contents(content)


def _font(base: str) -> DictionaryObject:
    return DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject(f"/{base}"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }
    )


def _pdf_text(text: str) -> str:
    """Encode for a WinAnsi string literal: curly quotes and accents survive; anything else becomes '?'."""
    encoded = text.encode("cp1252", errors="replace").decode("latin-1")
    return encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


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
