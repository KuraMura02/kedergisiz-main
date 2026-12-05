"""Cut a spherical panorama into ordinary perspective pictures.

A model trained on normal photos misreads a stretched sphere, so a panorama is never sent to AI
as it is: it is re-projected into several flat views, each with a known direction.
"""

from __future__ import annotations

import io
import math

from PIL import Image

VIEW_FOV = 90.0
VIEW_PITCH = -15.0  # slightly down: kerbs, steps and the surface matter most
VIEW_SIZE = 1024
MIN_COVERED = 0.6


class ProjectionUnavailable(RuntimeError):
    pass


def _libs():
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise ProjectionUnavailable("Не установлены numpy и opencv-python-headless.") from exc
    return cv2, np


def perspective(source, yaw: float, pitch: float, *, fov: float = VIEW_FOV, size: int = VIEW_SIZE,
                haov: float = 360.0, vaov: float = 180.0, voffset: float = 0.0):
    """(view, covered share). `source` is an H×W×3 array; yaw/pitch in picture coordinates."""
    cv2, np = _libs()
    height, width = source.shape[:2]
    focal = size / 2 / math.tan(math.radians(fov) / 2)
    grid = (np.arange(size, dtype=np.float32) + 0.5 - size / 2) / focal
    x, y = np.meshgrid(grid, -grid)  # y up
    z = np.ones_like(x)
    p, a = math.radians(pitch), math.radians(yaw)
    y, z = y * math.cos(p) + z * math.sin(p), z * math.cos(p) - y * math.sin(p)
    x, z = x * math.cos(a) + z * math.sin(a), z * math.cos(a) - x * math.sin(a)
    lon = np.degrees(np.arctan2(x, z))
    lat = np.degrees(np.arctan2(y, np.hypot(x, z)))
    col = (lon / haov + 0.5) * width - 0.5
    row = (0.5 - (lat - voffset) / vaov) * height - 0.5
    inside = (np.abs(lon) <= haov / 2) & (np.abs(lat - voffset) <= vaov / 2)
    if haov >= 359:
        col = np.mod(col, width)
        border = cv2.BORDER_WRAP
    else:
        border = cv2.BORDER_CONSTANT
    view = cv2.remap(source, col.astype(np.float32), np.clip(row, 0, height - 1).astype(np.float32),
                     cv2.INTER_LINEAR, borderMode=border)
    view[~inside] = 0
    return view, float(inside.mean())


def view_directions(haov: float) -> list[float]:
    if haov >= 359:
        return [0.0, 90.0, 180.0, -90.0]
    count = max(1, math.ceil(haov / VIEW_FOV))
    step = haov / count
    return [round(-haov / 2 + step * (i + 0.5), 1) for i in range(count)]


def split(data: bytes, geometry: dict) -> list[tuple[dict, bytes]]:
    """[({yaw, pitch, fov}, jpeg)] for the covered directions of one panorama."""
    cv2, np = _libs()
    with Image.open(io.BytesIO(data)) as img:
        source = np.asarray(img.convert("RGB"))
    out = []
    for yaw in view_directions(geometry["haov"]):
        view, covered = perspective(source, yaw, VIEW_PITCH, haov=geometry["haov"], vaov=geometry["vaov"],
                                    voffset=geometry["voffset"])
        if covered < MIN_COVERED and geometry["haov"] >= 359:
            continue
        buf = io.BytesIO()
        Image.fromarray(view).save(buf, format="JPEG", quality=85)
        out.append(({"yaw": yaw, "pitch": VIEW_PITCH, "fov": VIEW_FOV}, buf.getvalue()))
    return out
