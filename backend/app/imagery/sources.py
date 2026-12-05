"""Adapters for open street-level / geotagged photo sources.

Only published APIs are used. Images are never mirrored: we keep metadata, a link to the
original and the provider's own preview URL. `POLICIES` records what each source's licence
or terms let us do with a picture.
"""

from __future__ import annotations

import html
import logging
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger("kedergisiz.imagery")

BBox = tuple[float, float, float, float]  # south, west, north, east
CC_BY_SA = ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/")


class SourceError(RuntimeError):
    """The source could not be queried; the area stays 'not checked'."""


class SourceBusy(SourceError):
    """Temporary refusal (rate limit, server trouble): try again later."""


@dataclass(frozen=True)
class Policy:
    label: str
    ai_allowed: bool
    routing_allowed: bool
    terms_url: str
    note: str


POLICIES: dict[str, Policy] = {
    "kartaview": Policy(
        "KartaView", True, True, "https://kartaview.org/terms",
        "Снимки по лицензии CC BY-SA 4.0: нужна атрибуция, производные — на тех же условиях."),
    "panoramax": Policy(
        "Panoramax", True, True, "https://panoramax.fr/",
        "Открытые снимки; лицензия указана у каждого снимка (CC BY-SA 4.0 или Etalab 2.0)."),
    "commons": Policy(
        "Wikimedia Commons", True, True, "https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia",
        "Берутся только снимки со свободной лицензией; автор и лицензия указаны у каждого."),
    "mapillary": Policy(
        "Mapillary", False, False, "https://www.mapillary.com/terms",
        "CC BY-SA, нужна атрибуция Mapillary. Условия (§5.1) запрещают использовать сервис для "
        "навигации и построения маршрутов, поэтому эти снимки на маршруты не влияют. Передачу "
        "внешнему AI условия прямо не описывают: она выключена, пока владелец не включит."),
}


def policy_for(source: str, *, mapillary_ai: bool = False) -> Policy:
    base = POLICIES[source]
    if source == "mapillary" and mapillary_ai:
        return Policy(base.label, True, base.routing_allowed, base.terms_url, base.note)
    return base


@dataclass(frozen=True)
class Tile:
    source: str
    key: str
    south: float
    west: float
    north: float
    east: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.south + self.north) / 2, (self.west + self.east) / 2


@dataclass
class ExternalImage:
    source: str
    external_id: str
    latitude: float
    longitude: float
    source_url: str
    thumb_url: str
    image_url: str
    author: str
    license: str
    license_url: str
    captured_at: datetime | None = None
    heading: float | None = None
    is_pano: bool = False
    accuracy_m: float | None = None
    sequence_id: str | None = None
    title: str | None = None


@dataclass
class TileResult:
    images: list[ExternalImage] = field(default_factory=list)
    truncated: bool = False  # the source holds more than we were able to list


def grid(source: str, bbox: BBox, size_m: float) -> list[Tile]:
    south, west, north, east = bbox
    dlat = size_m / 111_320
    dlng = size_m / (111_320 * math.cos(math.radians((south + north) / 2)))
    rows, cols = max(1, math.ceil((north - south) / dlat)), max(1, math.ceil((east - west) / dlng))
    # never ask beyond the area: a dense neighbourhood outside it would use up the source's result limit
    return [Tile(source, f"{r}x{c}", round(south + r * dlat, 6), round(west + c * dlng, 6),
                 round(min(north, south + (r + 1) * dlat), 6), round(min(east, west + (c + 1) * dlng), 6))
            for r in range(rows) for c in range(cols)]


def _float(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _date(value) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class Source:
    name = ""
    tile_size_m = 1000.0
    pause_s = 0.2

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    @property
    def available(self) -> bool:
        return True

    def unavailable_reason(self) -> str | None:
        return None

    def tiles(self, bbox: BBox) -> list[Tile]:
        return grid(self.name, bbox, self.tile_size_m)

    def fetch(self, tile: Tile) -> TileResult:
        raise NotImplementedError

    def _json(self, url: str, params: dict, headers: dict | None = None, attempts: int = 3) -> dict:
        for attempt in range(attempts):
            try:
                resp = self.client.get(url, params=params, headers=headers or {})
            except httpx.HTTPError as exc:
                if attempt + 1 == attempts:
                    raise SourceError(f"{self.name}: {type(exc).__name__}") from exc
            else:
                if resp.status_code == 200:
                    try:
                        body = resp.json()
                    except ValueError as exc:
                        raise SourceError(f"{self.name}: invalid JSON") from exc
                    if "error" not in body:
                        return body
                    reason = str(body["error"])[:200]
                else:
                    reason = f"HTTP {resp.status_code}"
                if attempt + 1 == attempts or resp.status_code in (400, 401, 403):
                    raise SourceError(f"{self.name}: {reason}")
            time.sleep(self.pause_s * 5 * (attempt + 1))
        raise SourceError(f"{self.name}: no response")


class KartaView(Source):
    name = "kartaview"
    tile_size_m = 690.0  # a 500 m circle (the API maximum) covers the whole square
    url = "https://api.kartaview.org/2.0/photo/"
    max_pages = 20

    def fetch(self, tile: Tile) -> TileResult:
        lat, lng = tile.center
        out = TileResult()
        for page in range(1, self.max_pages + 1):
            result = self._json(self.url, {"lat": f"{lat:.6f}", "lng": f"{lng:.6f}", "radius": 500,
                                           "itemsPerPage": 100, "page": page}).get("result") or {}
            for item in result.get("data") or []:
                image = self.parse(item)
                if image:
                    out.images.append(image)
            if not result.get("hasMoreData"):
                return out
            time.sleep(self.pause_s)
        out.truncated = True
        return out

    def parse(self, item: dict) -> ExternalImage | None:
        lat, lng = _float(item.get("lat")), _float(item.get("lng"))
        thumb = item.get("imageLthUrl") or item.get("imageThUrl")
        image = item.get("imageProcUrl") or thumb
        if lat is None or lng is None or not thumb or not item.get("id"):
            return None
        if item.get("visibility", "public") != "public" or item.get("status", "active") != "active":
            return None
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        return ExternalImage(
            source=self.name, external_id=str(item["id"]), latitude=lat, longitude=lng,
            source_url=f"https://kartaview.org/details/{item.get('sequenceId')}/{item.get('sequenceIndex')}",
            thumb_url=thumb, image_url=image,
            author=user.get("username") or "участник KartaView (имя — на странице снимка)",
            license=CC_BY_SA[0], license_url=CC_BY_SA[1], captured_at=_date(item.get("shotDate")),
            heading=_float(item.get("heading")), is_pano=item.get("projection") == "SPHERE",  # only a full sphere
            accuracy_m=_float(item.get("gpsAccuracy")) or None,  # 0 means "not reported"
            sequence_id=str(item.get("sequenceId") or "") or None)


class Panoramax(Source):
    name = "panoramax"
    url = "https://api.panoramax.xyz/api/search"
    limit = 1000
    tile_size_m = 4500.0

    max_splits = 2  # a full answer is asked again in quarters, at most this many levels deep

    def fetch(self, tile: Tile, depth: int = 0) -> TileResult:
        body = self._json(self.url, {"bbox": f"{tile.west},{tile.south},{tile.east},{tile.north}",
                                     "limit": self.limit})
        features = body.get("features") or []
        images = [i for i in (self.parse(f) for f in features) if i]
        if len(features) < self.limit:
            return TileResult(images)
        if depth >= self.max_splits:
            return TileResult(images, truncated=True)
        lat, lng = tile.center
        found = {i.external_id: i for i in images}
        truncated = False
        for south, north in ((tile.south, lat), (lat, tile.north)):
            for west, east in ((tile.west, lng), (lng, tile.east)):
                time.sleep(self.pause_s)
                part = self.fetch(Tile(tile.source, tile.key, south, west, north, east), depth + 1)
                found.update((i.external_id, i) for i in part.images)
                truncated = truncated or part.truncated
        return TileResult(list(found.values()), truncated=truncated)

    def parse(self, item: dict) -> ExternalImage | None:
        coords = (item.get("geometry") or {}).get("coordinates") or []
        assets, props = item.get("assets") or {}, item.get("properties") or {}
        thumb = (assets.get("thumb") or {}).get("href")
        image = (assets.get("sd") or {}).get("href")
        links = {x.get("rel"): x for x in item.get("links") or []}
        licence = links.get("license") or {}
        name = props.get("license") or (licence.get("title") or "").split("(")[-1].rstrip(")")
        if len(coords) < 2 or not thumb or not image or not re.match(r"(?i)(cc[- ]?by(-sa)?[- ]|etalab|cc0)", name or ""):
            return None
        if re.search(r"(?i)\b(nc|nd)\b", name):
            return None
        authors = [p.get("name") for p in item.get("providers") or [] if p.get("name")]
        fov = _float((props.get("pers:interior_orientation") or {}).get("field_of_view"))
        return ExternalImage(
            source=self.name, external_id=str(item.get("id")), latitude=float(coords[1]), longitude=float(coords[0]),
            source_url=f"https://api.panoramax.xyz/?focus=pic&pic={item.get('id')}",
            thumb_url=thumb, image_url=image, author=", ".join(authors) or "участник Panoramax",
            license=name, license_url=licence.get("href") or CC_BY_SA[1], captured_at=_date(props.get("datetime")),
            heading=_float(props.get("view:azimuth")), is_pano=fov == 360,
            accuracy_m=_float(props.get("quality:horizontal_accuracy")) or None, sequence_id=item.get("collection"))


def _camera_direction(metadata) -> float | None:
    """EXIF GPSImgDirection relative to true north; anything else stays unknown."""
    values = {m.get("name"): m.get("value") for m in metadata or [] if isinstance(m, dict)}
    if values.get("GPSImgDirectionRef") != "T":
        return None
    try:
        top, _, bottom = str(values.get("GPSImgDirection")).partition("/")
        degrees = float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return None
    return degrees if 0 <= degrees <= 360 else None


class Commons(Source):
    name = "commons"
    url = "https://commons.wikimedia.org/w/api.php"
    tile_size_m = 2800.0  # a 2 km circle covers the square
    pause_s = 1.5  # Wikimedia asks for gentle, serial requests
    limit = 500
    _ORBIT = re.compile(r"^File:ISS\d{3}")  # astronaut photos of the Earth, not of a street
    _FREE = re.compile(r"(?i)^(cc0|cc[ -]by(-sa)?([ -]|$)|public domain|pd)")

    def fetch(self, tile: Tile) -> TileResult:
        lat, lng = tile.center
        found = self._json(self.url, {
            "action": "query", "list": "geosearch", "gscoord": f"{lat:.6f}|{lng:.6f}", "gsradius": 2000,
            "gsnamespace": 6, "gslimit": self.limit, "format": "json"}).get("query", {}).get("geosearch", [])
        points = {item["pageid"]: item for item in found
                  if not self._ORBIT.match(item.get("title", ""))
                  and tile.south <= item["lat"] < tile.north and tile.west <= item["lon"] < tile.east}
        out = TileResult(truncated=len(found) >= self.limit)
        ids = list(points)
        for start in range(0, len(ids), 50):
            time.sleep(self.pause_s)
            pages = self._json(self.url, {
                "action": "query", "pageids": "|".join(map(str, ids[start:start + 50])), "prop": "imageinfo",
                "iiprop": "url|mime|extmetadata|commonmetadata", "iiurlwidth": 1280, "format": "json"}).get("query", {}).get("pages", {})
            for key, page in pages.items():
                image = self.parse(points.get(int(key)), page)
                if image:
                    out.images.append(image)
        return out

    def parse(self, point: dict | None, page: dict) -> ExternalImage | None:
        info = (page.get("imageinfo") or [None])[0]
        if not point or not info or info.get("mime") not in ("image/jpeg", "image/png"):
            return None
        meta = {k: v.get("value") for k, v in (info.get("extmetadata") or {}).items()}
        licence = str(meta.get("LicenseShortName") or "")
        if not self._FREE.match(licence) or re.search(r"(?i)\b(nc|nd)\b", licence):
            return None
        author = html.unescape(re.sub(r"<[^>]+>", "", str(meta.get("Artist") or ""))).strip()
        taken = str(meta.get("DateTimeOriginal") or "")[:19]
        thumb = info.get("thumburl") or info.get("url")
        return ExternalImage(
            source=self.name, external_id=str(point["pageid"]), latitude=point["lat"], longitude=point["lon"],
            source_url=info.get("descriptionurl"), thumb_url=thumb, image_url=thumb,
            author=author[:250] or "автор указан на странице файла", license=licence,
            license_url=meta.get("LicenseUrl") or info.get("descriptionurl"), captured_at=_date(taken),
            heading=_camera_direction(info.get("commonmetadata")),
            title=point.get("title", "")[5:250])


class Mapillary(Source):
    name = "mapillary"
    url = "https://graph.mapillary.com"
    tile_size_m = 1500.0
    limit = 2000
    FIELDS = ("id,geometry,computed_geometry,captured_at,compass_angle,computed_compass_angle,"
              "creator,is_pano,sequence,thumb_256_url,thumb_1024_url")

    def __init__(self, client: httpx.Client, token: str | None) -> None:
        super().__init__(client)
        self.token = (token or "").strip() or None

    @property
    def available(self) -> bool:
        return self.token is not None

    def unavailable_reason(self) -> str | None:
        return None if self.token else "не задан MAPILLARY_ACCESS_TOKEN — покрытие Mapillary не проверялось"

    def _auth(self) -> dict:
        if not self.token:
            raise SourceError("mapillary: MAPILLARY_ACCESS_TOKEN is not set")
        return {"Authorization": f"OAuth {self.token}"}  # header, so the token never appears in URLs

    def fetch(self, tile: Tile) -> TileResult:
        data = self._json(f"{self.url}/images", {
            "bbox": f"{tile.west},{tile.south},{tile.east},{tile.north}", "fields": self.FIELDS,
            "limit": self.limit}, headers=self._auth()).get("data") or []
        return TileResult([i for i in (self.parse(x) for x in data) if i], truncated=len(data) >= self.limit)

    def parse(self, item: dict) -> ExternalImage | None:
        coords = (item.get("computed_geometry") or item.get("geometry") or {}).get("coordinates") or []
        thumb = item.get("thumb_256_url") or item.get("thumb_1024_url")
        if len(coords) < 2 or not thumb or not item.get("id"):
            return None
        heading = item.get("computed_compass_angle", item.get("compass_angle"))
        return ExternalImage(
            source=self.name, external_id=str(item["id"]), latitude=float(coords[1]), longitude=float(coords[0]),
            source_url=f"https://www.mapillary.com/app/?pKey={item['id']}", thumb_url=thumb,
            image_url=item.get("thumb_1024_url") or thumb,
            author=(item.get("creator") or {}).get("username") or "участник Mapillary",
            license=CC_BY_SA[0], license_url="https://www.mapillary.com/terms",
            captured_at=_date(item.get("captured_at")), heading=_float(heading), is_pano=bool(item.get("is_pano")),
            sequence_id=item.get("sequence"))

    def refresh_urls(self, external_id: str) -> tuple[str, str]:
        """Mapillary preview links expire, so they are re-requested when needed."""
        body = self._json(f"{self.url}/{external_id}", {"fields": "thumb_256_url,thumb_1024_url"},
                          headers=self._auth())
        return body.get("thumb_256_url") or "", body.get("thumb_1024_url") or ""

    def detections(self, external_id: str) -> list[str]:
        """Class names found by Mapillary's own computer vision (not checked by anyone)."""
        data = self._json(f"{self.url}/{external_id}/detections", {"fields": "value"},
                          headers=self._auth()).get("data") or []
        return sorted({str(x["value"]) for x in data if x.get("value")})


def build_sources(names: list[str], client: httpx.Client, mapillary_token: str | None) -> list[Source]:
    out: list[Source] = []
    for name in names:
        if name == "mapillary":
            out.append(Mapillary(client, mapillary_token))
        elif name in ("kartaview", "panoramax", "commons"):
            out.append({"kartaview": KartaView, "panoramax": Panoramax, "commons": Commons}[name](client))
    return out


_IMAGE_HOSTS = {
    "kartaview": (".kartaview.org", ".openstreetcam.org"),
    "commons": ("upload.wikimedia.org", "thumb.wikimedia.org"),
    "mapillary": (".fbcdn.net", ".mapillary.com"),
}


def allowed_image_url(source: str, url: str) -> bool:
    """Only fetch pictures from the provider's own hosts (never an arbitrary address)."""
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return False
    if source == "panoramax":
        return "panoramax" in host
    return any(host == h.lstrip(".") or host.endswith(h) for h in _IMAGE_HOSTS.get(source, ()))


def download_image(client: httpx.Client, source: str, url: str, max_bytes: int) -> bytes:
    """One picture, held in memory for analysis; it is not written to our storage."""
    for _ in range(4):
        if not allowed_image_url(source, url):
            raise SourceError(f"{source}: image address is not on the provider's hosts")
        try:
            resp = client.get(url, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise SourceError(f"{source}: {type(exc).__name__}") from exc
        if resp.is_redirect:
            url = str(resp.url.join(resp.headers.get("location", "")))
            continue
        if resp.status_code != 200:
            kind = SourceBusy if resp.status_code == 429 or resp.status_code >= 500 else SourceError
            raise kind(f"{source}: HTTP {resp.status_code} for the picture")
        if len(resp.content) > max_bytes:
            raise SourceError(f"{source}: picture is too large")
        return resp.content
    raise SourceError(f"{source}: too many redirects")
