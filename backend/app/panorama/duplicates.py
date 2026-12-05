"""Recognise a re-saved, resized or turned copy of a panorama that is already bound to a place.

The signature is a tiny grey picture. A full turn of a sphere is a horizontal roll, so every
roll is compared. Cropped or edited copies are not recognised: moderation remains the check.
"""

from __future__ import annotations

import base64
import io

from PIL import Image

WIDTH, HEIGHT = 128, 32
SAME = 4.0  # mean grey-level difference; different frames of one street differ far more
FLAT = 8.0  # a picture with almost no detail cannot be told apart this way


def signature(data: bytes) -> bytes | None:
    """None when numpy is missing or the picture has too little detail (the exact hash still applies)."""
    try:
        import numpy as np
    except ImportError:
        return None
    with Image.open(io.BytesIO(data)) as img:
        small = img.convert("L").resize((WIDTH, HEIGHT), Image.BOX)
    return small.tobytes() if np.asarray(small).std() >= FLAT else None


def same_picture(mark: bytes | None, stored: str | None) -> bool:
    if not mark or not stored:
        return False
    import numpy as np

    a = np.frombuffer(mark, np.uint8).reshape(HEIGHT, WIDTH).astype(np.int16)
    b = np.frombuffer(base64.b64decode(stored), np.uint8).reshape(HEIGHT, WIDTH).astype(np.int16)
    return min(float(np.abs(a - np.roll(b, shift, 1)).mean()) for shift in range(WIDTH)) <= SAME
