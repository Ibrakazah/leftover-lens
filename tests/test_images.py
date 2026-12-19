"""Image preparation: JPEG out, size cap, EXIF orientation, clear errors for bad uploads."""

from __future__ import annotations

import base64
import hashlib
import io
import warnings
import zlib

import pytest
from PIL import Image

from app.lens.images import MAX_INPUT_BYTES, MAX_PIXELS, ImageError, image_part, to_jpeg


def make_image(fmt: str, size: tuple[int, int] = (2000, 1000), exif_orientation: int | None = None) -> bytes:
    img = Image.new("RGB", size, (200, 120, 40))
    out = io.BytesIO()
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        img.save(out, format=fmt, exif=exif)
    else:
        img.save(out, format=fmt)
    return out.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_downscales_to_jpeg(fmt: str) -> None:
    jpeg = to_jpeg(make_image(fmt))
    with Image.open(io.BytesIO(jpeg)) as img:
        assert img.format == "JPEG"
        assert img.size == (1024, 512)


def test_small_images_are_not_upscaled() -> None:
    with Image.open(io.BytesIO(to_jpeg(make_image("PNG", (640, 480))))) as img:
        assert img.size == (640, 480)


def test_exif_rotation_is_applied() -> None:
    jpeg = to_jpeg(make_image("JPEG", (800, 400), exif_orientation=6))  # 6 = rotate 90° clockwise
    with Image.open(io.BytesIO(jpeg)) as img:
        assert img.size == (400, 800)


def test_image_part_hash_and_label() -> None:
    part = image_part(make_image("PNG", (300, 200)), label="Image 1: reference tray")
    raw = base64.b64decode(part.data_b64)
    assert part.media_type == "image/jpeg"
    assert part.sha256 == hashlib.sha256(raw).hexdigest()
    assert part.label == "Image 1: reference tray"
    assert image_part(make_image("PNG", (300, 200))).sha256 == part.sha256  # deterministic


@pytest.mark.parametrize("data", [b"", b"not an image", make_image("GIF", (10, 10))])
def test_bad_uploads_raise_image_error(data: bytes) -> None:
    with pytest.raises(ImageError):
        to_jpeg(data)


def test_too_large_upload_is_rejected() -> None:
    with pytest.raises(ImageError, match="larger"):
        to_jpeg(b"\0" * (MAX_INPUT_BYTES + 1))


def png_claiming(width: int, height: int) -> bytes:
    """A valid 1x1 PNG whose header claims width x height: tiny upload, huge decode."""
    out = io.BytesIO()
    Image.new("L", (1, 1)).save(out, format="PNG")
    data = bytearray(out.getvalue())
    assert data[12:16] == b"IHDR"
    data[16:20] = width.to_bytes(4, "big")
    data[20:24] = height.to_bytes(4, "big")
    data[29:33] = zlib.crc32(bytes(data[12:29])).to_bytes(4, "big")
    return bytes(data)


@pytest.mark.parametrize("side", [8200, 10_000, 20_000])  # 67 MP; 100 MP (Pillow warns); 400 MP (Pillow raises)
def test_too_many_pixels_are_rejected_before_decoding(side: int) -> None:
    assert side * side > MAX_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with pytest.raises(ImageError, match="larger than 64 megapixels"):
            to_jpeg(png_claiming(side, side))


def test_output_has_no_metadata() -> None:
    img = Image.new("RGB", (800, 400), (10, 200, 30))
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation: rotate 90 degrees clockwise
    exif[0x8825] = {1: "N", 2: (51.0, 30.0, 0.0)}  # GPS IFD
    out = io.BytesIO()
    xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/">secret</x:xmpmeta>'
    img.save(out, format="JPEG", exif=exif, comment=b"Owner: Jane Doe, School No. 5", xmp=xmp)
    with Image.open(io.BytesIO(out.getvalue())) as original:
        assert original.info.get("comment") and original.info.get("xmp")  # the input really has them
    jpeg = to_jpeg(out.getvalue())
    with Image.open(io.BytesIO(jpeg)) as clean:
        assert clean.size == (400, 800)  # orientation applied before the EXIF was dropped
        assert "comment" not in clean.info and "xmp" not in clean.info and "exif" not in clean.info
        assert not clean.getexif()
    assert b"Jane Doe" not in jpeg and b"secret" not in jpeg


def test_large_jpeg_is_decoded_at_reduced_scale() -> None:
    jpeg = to_jpeg(make_image("JPEG", (6000, 4000), exif_orientation=6))
    with Image.open(io.BytesIO(jpeg)) as img:
        assert img.size == (683, 1024)
