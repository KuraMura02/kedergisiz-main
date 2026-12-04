"""User photo intake: validate, strip EXIF, re-encode, safe private storage.

Same privacy rules as the AI service: no invented metadata, random filenames,
no traversal, originals not stored, served back only via authenticated app path.
"""

from __future__ import annotations

import io
import uuid
from pathlib import Path

from PIL import Image, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 50_000_000

ALLOWED = {"JPEG", "PNG", "WEBP"}


class PhotoValidationError(ValueError):
    pass


def _magic_ok(data: bytes) -> bool:
    if data.startswith(b"\xff\xd8\xff"):
        return True
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return True
    return False


def store_user_photo(
    data: bytes,
    *,
    storage_dir: str,
    max_file_size_bytes: int,
    max_image_dimension: int,
) -> tuple[str, bool]:
    """Returns (storage_path, exif_stripped=True). Raises PhotoValidationError."""
    if not data:
        raise PhotoValidationError("Empty file.")
    if len(data) > max_file_size_bytes:
        raise PhotoValidationError(f"File too large (limit {max_file_size_bytes} bytes).")
    if not _magic_ok(data):
        raise PhotoValidationError("Unsupported or corrupted image (JPEG/PNG/WEBP only).")
    try:
        probe = Image.open(io.BytesIO(data)); probe.verify()
        img = Image.open(io.BytesIO(data))
        if (img.format or "").upper() not in ALLOWED:
            raise PhotoValidationError("Unsupported image format.")
        img.load()
    except PhotoValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise PhotoValidationError("File is not a valid image.") from exc

    if img.mode != "RGB":
        img = img.convert("RGB")
    else:
        img = img.copy()
    img.info.clear()
    w, h = img.size
    longest = max(w, h)
    if longest > max_image_dimension:
        scale = max_image_dimension / float(longest)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)

    root = Path(storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.jpg"
    out_path = (root / name).resolve()
    if root != out_path and root not in out_path.parents:
        raise PhotoValidationError("Invalid storage path.")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)  # no exif -> stripped
    out_path.write_bytes(buf.getvalue())
    return str(out_path), True
