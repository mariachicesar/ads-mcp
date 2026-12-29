"""Turn a source photo into an upload-ready JPEG: upright, no metadata, resized."""
from __future__ import annotations

import math
import os
import tempfile

from PIL import Image, ImageOps

from shared.scheduling import sha256_file

JPEG_QUALITY = 88


class PhotoError(Exception):
    """A source photo could not be read or converted."""


def default_cache_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "ads-mcp", "photos")


def _upright_rgb(img: Image.Image) -> Image.Image:
    """Apply the EXIF orientation and flatten onto a new white canvas, which carries no metadata."""
    img = ImageOps.exif_transpose(img)
    canvas = Image.new("RGB", img.size, "white")
    if "A" in img.getbands() or "transparency" in img.info:
        rgba = img.convert("RGBA")
        canvas.paste(rgba, mask=rgba)
    else:
        canvas.paste(img.convert("RGB"))
    return canvas


def _pad_to_ratio(img: Image.Image, fit_ratio: tuple[float, float]) -> Image.Image:
    """Centre the photo on white so width/height lands inside fit_ratio. Returns img if it already does."""
    low, high = fit_ratio
    width, height = img.size
    if width / height < low:
        size = (math.ceil(round(height * low, 6)), height)
    elif width / height > high:
        size = (width, math.ceil(round(width / high, 6)))
    else:
        return img
    canvas = Image.new("RGB", size, "white")
    canvas.paste(img, ((size[0] - width) // 2, (size[1] - height) // 2))
    return canvas


def _save_jpeg(img: Image.Image, path: str) -> None:
    """Write through a temp file so a failed save never leaves a partial file to be reused."""
    fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=os.path.dirname(path) or ".")
    os.close(fd)
    try:
        img.save(tmp, "JPEG", quality=JPEG_QUALITY)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def prepare_photo(
    src: str,
    out_dir: str,
    *,
    max_edge: int = 2048,
    fit_ratio: tuple[float, float] | None = None,
) -> dict:
    """Prepare src as a JPEG in out_dir, reusing an earlier output for the same source and settings.

    fit_ratio is (min width/height, max width/height); a photo outside it is padded with white.
    """
    try:
        suffix = f"-fit{fit_ratio[0]}-{fit_ratio[1]}" if fit_ratio else ""
        path = os.path.join(out_dir, f"{sha256_file(src)}-{max_edge}{suffix}.jpg")
        with Image.open(src) as source:
            img = _upright_rgb(source)
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)  # shrinks only
        padded = False
        if fit_ratio:
            fitted = _pad_to_ratio(img, fit_ratio)
            padded, img = fitted is not img, fitted
        if not os.path.exists(path):
            os.makedirs(out_dir, exist_ok=True)
            _save_jpeg(img, path)
        with Image.open(path) as out:
            width, height = out.size
        return {
            "path": path,
            "sha256": sha256_file(path),
            "width": width,
            "height": height,
            "bytes": os.path.getsize(path),
            "padded": padded,
        }
    except Exception as exc:  # Pillow raises OSError, ValueError, SyntaxError, DecompressionBombError...
        raise PhotoError(f"Could not prepare photo {os.path.basename(src)}: {exc}") from exc
