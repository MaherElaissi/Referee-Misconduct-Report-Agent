from io import BytesIO

import pytest
from PIL import Image, features

from referee_report_agent.preprocessing import MAX_EDGE, UnsupportedFile, prepare

ORIENTATION = 0x0112


def image_bytes(size=(4000, 3000), fmt="JPEG", orientation=None, mode="RGB", **save_args) -> bytes:
    image = Image.new(mode, size, "white")
    if orientation:
        exif = Image.Exif()
        exif[ORIENTATION] = orientation
        save_args["exif"] = exif
    out = BytesIO()
    image.save(out, fmt, **save_args)
    return out.getvalue()


def open_result(data: bytes) -> Image.Image:
    return Image.open(BytesIO(data))


def test_large_photo_is_capped_and_returned_as_jpeg():
    [page] = prepare(image_bytes((4000, 3000)))
    assert (page.width, page.height) == (MAX_EDGE, 2304)
    assert open_result(page.data).format == "JPEG"
    assert page.mime_type == "image/jpeg"
    assert not page.low_resolution


def test_exif_rotation_is_applied():
    # Orientation 6 = the camera was turned 90 degrees; pixels are stored landscape, shown portrait.
    [page] = prepare(image_bytes((3000, 2000), orientation=6))
    assert page.height > page.width


def test_small_image_is_not_enlarged_and_is_flagged():
    [page] = prepare(image_bytes((1280, 960)))
    assert (page.width, page.height) == (1280, 960)
    assert page.low_resolution  # typical of a photo Telegram compressed


def test_png_with_transparency_is_converted():
    [page] = prepare(image_bytes((2000, 1500), fmt="PNG", mode="RGBA"))
    assert open_result(page.data).mode == "RGB"


def test_pdf_pages_are_rendered():
    pages = [Image.new("RGB", (850, 1100), "white") for _ in range(2)]
    out = BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    result = prepare(out.getvalue())
    assert [p.page for p in result] == [1, 2]
    assert max(result[0].width, result[0].height) == pytest.approx(MAX_EDGE, abs=2)


def test_heic_from_an_iphone_is_read():
    try:
        data = image_bytes((2000, 1500), fmt="HEIF")
    except (KeyError, OSError):
        pytest.skip("HEIF encoder not available on this platform")
    [page] = prepare(data)
    assert (page.width, page.height) == (2000, 1500)


@pytest.mark.parametrize("fmt", ["AVIF", "WEBP"])
def test_newer_android_formats_are_read(fmt):
    if not features.check(fmt.lower()):
        pytest.skip(f"Pillow built without {fmt}")
    [page] = prepare(image_bytes((2000, 1500), fmt=fmt))
    assert (page.width, page.height) == (2000, 1500)


def test_enhance_still_returns_a_valid_image():
    [page] = prepare(image_bytes((2000, 1500)), enhance=True)
    assert open_result(page.data).size == (2000, 1500)


@pytest.mark.parametrize("data", [b"hello", b"%PDF-1.7 broken", b""])
def test_unreadable_files_are_rejected(data):
    with pytest.raises(UnsupportedFile):
        prepare(data)


def test_original_bytes_are_untouched():
    original = image_bytes((4000, 3000), orientation=6)
    copy = bytes(original)
    prepare(original)
    assert original == copy
