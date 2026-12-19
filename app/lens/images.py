"""Image preparation for vision calls: decode, fix phone orientation, downscale, JPEG, base64, hash."""

from __future__ import annotations

import base64
import hashlib
import io
from typing import Final

from PIL import Image, ImageOps, UnidentifiedImageError

from app.llm import ImagePart

MAX_SIDE: Final = 1024
JPEG_QUALITY: Final = 85
MAX_INPUT_BYTES: Final = 4 * 1024 * 1024
"""Vercel's request body limit is 4.5 MB; the browser downsizes before upload, this is the server's guard."""
ALLOWED_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP", "MPO"})
"""MPO: some phone cameras save multi-picture JPEGs."""


class ImageError(ValueError):
    """The upload is not a usable image (wrong type, corrupt, too large)."""


def to_jpeg(data: bytes, *, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> bytes:
    """Decode any allowed image, apply EXIF orientation, fit into max_side x max_side, re-encode as JPEG."""
    if len(data) > MAX_INPUT_BYTES:
        raise ImageError(f"image is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MB")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED_FORMATS:
                raise ImageError(f"unsupported image type {probe.format!r}; use JPEG, PNG or WebP")
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            fixed = ImageOps.exif_transpose(img)
            rgb = fixed.convert("RGB")
    except ImageError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise ImageError(f"cannot read the image: {exc}") from exc
    rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    rgb.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def image_part(data: bytes, *, label: str = "", max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> ImagePart:
    """Prepare one image for `structured(images=...)`."""
    jpeg = to_jpeg(data, max_side=max_side, quality=quality)
    return ImagePart(
        media_type="image/jpeg",
        data_b64=base64.b64encode(jpeg).decode("ascii"),
        sha256=hashlib.sha256(jpeg).hexdigest(),
        label=label,
    )
