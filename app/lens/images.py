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
MAX_PIXELS: Final = 64_000_000
"""Decoded size cap, checked from the header before decoding: a 0.5 MB PNG can claim 169 MP (about 1.5 GB once
decoded). Phones take 12-50 MP (8160 x 6144 = 50.1 MP), and the browser downsizes to 1600 px anyway."""


class ImageError(ValueError):
    """The upload is not a usable image (wrong type, corrupt, too large)."""


def to_jpeg(data: bytes, *, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> bytes:
    """Decode any allowed image, apply EXIF orientation, fit into max_side x max_side, re-encode as JPEG.

    The output carries no metadata: no EXIF (GPS), XMP or comment. Errors are ImageError; a too large image
    says "larger than" (the API answers 413 to those, 415 to the others).
    """
    if len(data) > MAX_INPUT_BYTES:
        raise ImageError(f"image is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MB")
    too_many_pixels = f"image is larger than {MAX_PIXELS // 1_000_000} megapixels"
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED_FORMATS:
                raise ImageError(f"unsupported image type {probe.format!r}; use JPEG, PNG or WebP")
            if probe.width * probe.height > MAX_PIXELS:
                raise ImageError(too_many_pixels)
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            # JPEG only: decode at 1/2, 1/4 or 1/8 scale when that still leaves 2x the output size.
            img.draft("RGB", (2 * max_side, 2 * max_side))
            ImageOps.exif_transpose(img, in_place=True)
            rgb = img if img.mode == "RGB" else img.convert("RGB")  # no extra full-size copies
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            rgb.info.clear()  # Pillow would copy the upload's JPEG comment into the output
            out = io.BytesIO()
            rgb.save(out, format="JPEG", quality=quality, optimize=True, comment=b"")
    except ImageError:
        raise
    except Image.DecompressionBombError as exc:  # over 2 x Pillow's own limit: same answer as our cap
        raise ImageError(too_many_pixels) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageError(f"cannot read the image: {exc}") from exc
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
