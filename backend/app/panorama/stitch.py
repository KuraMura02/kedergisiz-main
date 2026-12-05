"""Build a panorama from overlapping photos (or video frames) taken from ONE spot.

Only real pixels are used: nothing is generated or filled in. The result states its real angular
coverage, so a half circle is never called a 360° panorama. Photos taken while walking forward
cannot form a panorama (the viewpoint moves) and are expected to fail.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..photos import PhotoValidationError, check_image

MAX_SIDE = 1600
MAX_FRAMES = 30
VIDEO_FRAMES = 24
MAX_OUTPUT_WIDTH = 4096
MAX_VIDEO_PIXELS = 36_000_000  # 8K
MAX_VIDEO_COUNT = 18_000  # frames: five to ten minutes
MIN_HAOV = 45.0  # three turned frames cover more; less means the camera slid along a flat surface
HINT = ("Снимайте с одного места, поворачиваясь вокруг себя, с перекрытием соседних кадров 30–50%, "
        "без изменения зума.")


class StitchError(ValueError):
    pass


class StitchUnavailable(RuntimeError):
    pass


def _libs():
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise StitchUnavailable("Склейка недоступна: не установлены opencv-python-headless и numpy.") from exc
    return cv2, np


@dataclass
class Stitched:
    image: object  # H×W×3 BGR array
    haov: float
    vaov: float
    voffset: float
    used: int
    given: int


def _shrink(cv2, image, side=MAX_SIDE):
    h, w = image.shape[:2]
    scale = side / max(h, w)
    return image if scale >= 1 else cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def decode(files: list[bytes]) -> list:
    cv2, np = _libs()
    out = []
    for data in files:
        try:
            check_image(data)  # OpenCV alone accepts many more formats and gigapixel pictures
        except PhotoValidationError as exc:
            raise StitchError(str(exc)) from exc
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)  # applies EXIF rotation
        if image is None:
            raise StitchError("Один из файлов не является изображением JPEG/PNG/WEBP.")
        out.append(_shrink(cv2, image))
    return out


def is_video(data: bytes) -> bool:
    """An MP4/MOV or WEBM container by its first bytes; the file name proves nothing."""
    return data[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip") or data.startswith(b"\x1aE\xdf\xa3")


def video_frames(path: str) -> list:
    """The sharpest frame of each of VIDEO_FRAMES equal slices of the clip."""
    cv2, np = _libs()
    capture = cv2.VideoCapture(path)
    try:
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if not capture.isOpened() or total < 8:
            raise StitchError("Видео не читается или слишком короткое.")
        if capture.get(cv2.CAP_PROP_FRAME_WIDTH) * capture.get(cv2.CAP_PROP_FRAME_HEIGHT) > MAX_VIDEO_PIXELS:
            raise StitchError("Разрешение видео слишком велико (не больше 8K).")
        if total > MAX_VIDEO_COUNT:
            raise StitchError("Видео слишком длинное: достаточно одного медленного оборота (до пяти минут).")
        slice_len = max(1, total // VIDEO_FRAMES)
        step = max(1, slice_len // 5)
        best: dict[int, tuple] = {}
        number = 0
        while number < total and capture.grab():
            if number % step == 0:
                ok, frame = capture.retrieve()
                if ok:
                    frame = _shrink(cv2, frame, 1280)
                    sharp = cv2.Laplacian(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
                    key = number // slice_len
                    if key not in best or sharp > best[key][0]:
                        best[key] = (sharp, frame)
            number += 1
    finally:
        capture.release()
    frames = []
    previous = None
    for key in sorted(best):
        small = cv2.resize(cv2.cvtColor(best[key][1], cv2.COLOR_BGR2GRAY), (64, 36)).astype(np.int16)
        if previous is None or np.abs(small - previous).mean() > 4:  # the camera has actually turned
            frames.append(best[key][1])
            previous = small
    if len(frames) < 3:
        raise StitchError("В видео камера почти не поворачивается: панораму из него не собрать. " + HINT)
    return frames[:MAX_FRAMES]


def stitch(images: list) -> Stitched:
    cv2, _ = _libs()
    try:
        return _stitch(images)
    except (cv2.error, MemoryError) as exc:  # degenerate input must not become a server error
        raise StitchError("Кадры не удалось склеить. " + HINT) from exc


def _stitch(images: list) -> Stitched:
    cv2, np = _libs()
    if len(images) < 3:
        raise StitchError("Нужно не меньше трёх перекрывающихся кадров. " + HINT)
    if len(images) > MAX_FRAMES:
        raise StitchError(f"Не больше {MAX_FRAMES} кадров за раз.")
    cv2.setRNGSeed(0)
    finder = cv2.SIFT_create(nfeatures=2500)
    features = [cv2.detail.computeImageFeatures2(finder, image) for image in images]
    # the last argument switches off OpenCV's default of dropping pairs that match "too well":
    # it silently lost sharp, well overlapped frames and shortened the panorama
    matcher = cv2.detail_BestOf2NearestMatcher(False, 0.3, 6, 6, 1e9)
    matches = matcher.apply2(features)
    matcher.collectGarbage()
    keep = [int(i) for i in np.ravel(cv2.detail.leaveBiggestComponent(features, matches, 1.0))]
    if len(keep) < 3:
        raise StitchError("Кадры не перекрываются друг с другом. " + HINT)
    given = len(images)
    if len(keep) < given:
        images = [images[i] for i in keep]
        features = [cv2.detail.computeImageFeatures2(finder, image) for image in images]
        matches = matcher.apply2(features)
        matcher.collectGarbage()
    ok, cameras = cv2.detail_HomographyBasedEstimator().apply(features, matches, None)
    if not ok:
        raise StitchError("Не удалось определить повороты камеры. " + HINT)
    for camera in cameras:
        camera.R = camera.R.astype(np.float32)
    adjuster = cv2.detail_BundleAdjusterRay()
    adjuster.setConfThresh(1.0)
    ok, cameras = adjuster.apply(features, matches, cameras)
    if not ok:
        raise StitchError("Кадры не складываются в одну панораму (вероятно, камера смещалась). " + HINT)
    focal = float(np.median([c.focal for c in cameras]))
    if not 100 < focal < 20000:
        raise StitchError("Не удалось надёжно определить фокусное расстояние. " + HINT)
    rotations = cv2.detail.waveCorrect([np.copy(c.R) for c in cameras], cv2.detail.WAVE_CORRECT_HORIZ)
    for camera, rotation in zip(cameras, rotations):
        camera.R = rotation
    scale = min(focal, MAX_OUTPUT_WIDTH / (2 * math.pi))
    warper = cv2.PyRotationWarper("spherical", scale)
    corners, warped, masks = [], [], []
    for image, camera in zip(images, cameras):
        k = camera.K().astype(np.float32)
        k *= scale / focal
        k[2, 2] = 1
        small = cv2.resize(image, None, fx=scale / focal, fy=scale / focal, interpolation=cv2.INTER_AREA)
        corner, picture = warper.warp(small, k, camera.R, cv2.INTER_LINEAR, cv2.BORDER_REFLECT)
        _, mask = warper.warp(np.full(small.shape[:2], 255, np.uint8), k, camera.R, cv2.INTER_NEAREST,
                              cv2.BORDER_CONSTANT)
        if picture.shape[1] > 2.2 * math.pi * scale or picture.shape[0] > 1.2 * math.pi * scale:
            raise StitchError("Оценка поворотов неправдоподобна. " + HINT)
        corners.append(corner)
        warped.append(picture)
        masks.append(mask)
    compensator = cv2.detail.ExposureCompensator_createDefault(cv2.detail.ExposureCompensator_GAIN)
    compensator.feed(corners=corners, images=warped, masks=masks)
    sizes = [(p.shape[1], p.shape[0]) for p in warped]
    left, top, width, height = cv2.detail.resultRoi(corners=corners, sizes=sizes)
    blender = cv2.detail_MultiBandBlender()
    blender.setNumBands(4)
    blender.prepare((left, top, width, height))
    for i, (corner, picture, mask) in enumerate(zip(corners, warped, masks)):
        compensator.apply(i, corner, picture, mask)
        blender.feed(picture.astype(np.int16), mask, corner)
    result, covered = blender.blend(None, None)
    result = np.clip(result, 0, 255).astype(np.uint8)
    return _crop(cv2, np, result, np.asarray(covered), top, scale, len(images), given)


def _crop(cv2, np, image, mask, top: int, scale: float, used: int, given: int) -> Stitched:
    """Turn the spherical canvas into a picture with honest angles."""
    circle = int(round(2 * math.pi * scale))
    if image.shape[1] > circle:  # columns past a full turn repeat the first ones
        extra = image.shape[1] - circle
        head, head_mask = image[:, :extra].copy(), mask[:, :extra].copy()
        tail, tail_mask = image[:, circle:], mask[:, circle:]
        fill = (head_mask == 0) & (tail_mask > 0)
        head[fill] = tail[fill]
        head_mask[fill] = tail_mask[fill]
        image, mask = image[:, :circle].copy(), mask[:, :circle].copy()
        image[:, :extra], mask[:, :extra] = head, head_mask
    columns = (mask > 0).mean(axis=0) > 0.15
    if not columns.any():
        raise StitchError("Панорама получилась пустой. " + HINT)
    full = image.shape[1] >= circle - 2 and columns.mean() > 0.985
    if not full:
        if image.shape[1] >= circle - 2:  # a partial turn crossing the seam: move the hole to the edge
            doubled = np.concatenate([~columns, ~columns])
            run = best = end = 0
            for i, empty in enumerate(doubled):
                run = run + 1 if empty else 0
                if run > best:
                    best, end = run, i
            shift = -((end + 1) % len(columns))
            image, mask, columns = np.roll(image, shift, 1), np.roll(mask, shift, 1), np.roll(columns, shift)
        used_columns = np.flatnonzero(columns)
        image = image[:, used_columns[0]:used_columns[-1] + 1]
        mask = mask[:, used_columns[0]:used_columns[-1] + 1]
    # keep the rows that are almost completely filled
    rows = (mask > 0).mean(axis=1)
    good = np.flatnonzero(rows > 0.9)
    if len(good) < 50:
        good = np.flatnonzero(rows > 0.5)
    if len(good) < 50:
        raise StitchError("Общая по высоте часть кадров слишком мала. " + HINT)
    first, last = int(good[0]), int(good[-1]) + 1
    image, mask = image[first:last], mask[first:last]
    holes = (mask == 0).astype(np.uint8)
    image[holes > 0] = 0  # unfilled places stay black: nothing is invented
    haov = 360.0 if full else math.degrees(image.shape[1] / scale)
    if haov < MIN_HAOV:
        raise StitchError("Камера почти не поворачивалась: это не панорама. " + HINT)
    # spherical warper: row / scale is the angle from straight up
    upper = 90.0 - math.degrees((top + first) / scale)
    lower = 90.0 - math.degrees((top + last) / scale)
    return Stitched(image, round(min(haov, 360.0), 1), round(upper - lower, 1), round((upper + lower) / 2, 1),
                    used, given)


def encode(result: Stitched) -> bytes:
    cv2, _ = _libs()
    ok, buf = cv2.imencode(".jpg", result.image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise StitchError("Не удалось сохранить панораму.")
    return buf.tobytes()
