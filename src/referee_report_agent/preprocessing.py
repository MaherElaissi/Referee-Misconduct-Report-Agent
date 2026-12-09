"""Turn an uploaded gamesheet file into images ready for the vision model (task T17).

Accepts JPEG (including Android Ultra HDR), PNG, WebP, AVIF, HEIC/HEIF (iPhone and some Android phones) and
PDF scans. The original bytes are never changed; callers keep them for the audit trail and send only the
prepared copies to the AI.
"""

from dataclasses import dataclass
from io import BytesIO

import pypdfium2
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()

MAX_EDGE = 3072  # px on the long edge; more costs tokens without helping the model read handwriting
LOW_RESOLUTION_EDGE = 1600  # below this, the photo was probably compressed by Telegram
MAX_PDF_PAGES = 4
JPEG_QUALITY = 90


class UnsupportedFile(ValueError):
    """The upload is not an image or PDF we can read."""


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    width: int
    height: int
    page: int = 1  # 1-based page number for PDFs
    low_resolution: bool = False
    mime_type: str = "image/jpeg"


def prepare(data: bytes, *, max_edge: int = MAX_EDGE, enhance: bool = False) -> list[PreparedImage]:
    """Return one upright, size-capped JPEG per page.

    `enhance` stretches the contrast, which helps faint pencil or a dim photo.
    """
    pages = _render_pdf(data, max_edge) if data.startswith(b"%PDF") else [_open_image(data)]
    return [_finish(image, page, max_edge, enhance) for page, image in enumerate(pages, start=1)]


def _open_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise UnsupportedFile("not a readable image or PDF") from exc
    return ImageOps.exif_transpose(image)  # phones store rotation in EXIF instead of rotating pixels


def _render_pdf(data: bytes, max_edge: int) -> list[Image.Image]:
    try:
        pdf = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as exc:
        raise UnsupportedFile("not a readable PDF") from exc
    try:
        if len(pdf) == 0:
            raise UnsupportedFile("the PDF has no pages")
        images = []
        for index in range(min(len(pdf), MAX_PDF_PAGES)):
            page = pdf[index]
            scale = max_edge / max(page.get_size())  # page size is in points (1/72 in)
            images.append(page.render(scale=scale).to_pil())
        return images
    finally:
        pdf.close()


def _finish(image: Image.Image, page: int, max_edge: int, enhance: bool) -> PreparedImage:
    low_resolution = max(image.size) < LOW_RESOLUTION_EDGE
    image = image.convert("RGB")  # drops alpha and palette modes JPEG cannot store
    image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)  # only ever shrinks
    if enhance:
        image = ImageOps.autocontrast(image, cutoff=1)
    out = BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return PreparedImage(
        data=out.getvalue(), width=image.width, height=image.height, page=page, low_resolution=low_resolution
    )
