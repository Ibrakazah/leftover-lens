"""Image preparation: JPEG out, size cap, EXIF orientation, clear errors for bad uploads."""

from __future__ import annotations

import base64
import hashlib
import io

import pytest
from PIL import Image

from app.lens.images import MAX_INPUT_BYTES, ImageError, image_part, to_jpeg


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
