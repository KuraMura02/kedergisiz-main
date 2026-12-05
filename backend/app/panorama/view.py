"""How one panoramic picture is shown in the viewer.

Angles are in picture coordinates: yaw 0 is the centre of the image. `north` is the compass
bearing of that centre; without it the viewer shows no compass and places nothing by bearing.
"""

from __future__ import annotations

from ..models import Photo

FULL_DEG = 359.0
METHODS = {
    "camera360": "снято 360°-камерой (загружено участником)",
    "stitched_photos": "склеено из обычных фотографий участника",
    "stitched_video": "склеено из кадров видео участника",
    "source": "360°-панорама из открытого источника",
}


def is_panoramic(photo: Photo) -> bool:
    return bool(photo.is_pano or photo.pano)


def geometry_of(photo: Photo) -> dict | None:
    """Angular coverage of a panoramic picture, or None for an ordinary photo."""
    if not is_panoramic(photo):
        return None
    info = photo.pano or {}
    haov = float(info.get("haov", 360.0))
    return {
        "haov": haov, "vaov": float(info.get("vaov", 180.0)), "voffset": float(info.get("voffset", 0.0)),
        "full": haov >= FULL_DEG, "method": info.get("method", "source"),
        "method_label": METHODS.get(info.get("method", "source"), METHODS["source"]),
        "frames": info.get("frames"), "north": photo.heading,
    }
