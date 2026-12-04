"""Download a street extract for one region from Overpass (OpenStreetMap, ODbL).

Usage (from backend/):  python -m app.routing.import_osm [--name kyzylorda] [--bbox S,W,N,E]

Be gentle: Overpass is a shared free server. Run occasionally, never per request.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time

import httpx

from ..config import get_settings
from .graph import build_graph
from .service import USER_AGENT, data_dir


def overpass_query(bbox: str) -> str:
    return f"[out:json][timeout:180];way[highway]({bbox});out body;>;out body qt;"


def download(bbox: str, url: str, attempts: int = 5) -> dict:
    delay = 10.0
    for attempt in range(1, attempts + 1):
        try:
            resp = httpx.post(url, data={"data": overpass_query(bbox)}, headers={"User-Agent": USER_AGENT},
                              timeout=200.0)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("remark"):  # Overpass reports partial results here
                    raise ValueError(data["remark"])
                return data
            problem = f"HTTP {resp.status_code}"
        except (httpx.HTTPError, ValueError) as exc:
            problem = f"{type(exc).__name__}: {str(exc)[:200]}"
        if attempt < attempts:
            print(f"attempt {attempt} failed ({problem}); retry in {delay:.0f}s", file=sys.stderr)
            time.sleep(delay)
            delay *= 2
    raise RuntimeError(f"Overpass download failed: {problem}")


def import_region(name: str, bbox: str) -> str:
    parts = [float(p) for p in bbox.split(",")]
    if len(parts) != 4 or parts[0] >= parts[2] or parts[1] >= parts[3]:
        raise ValueError("bbox must be south,west,north,east")
    if not name.replace("-", "").replace("_", "").isalnum():
        raise ValueError("region name must be alphanumeric")
    data = download(",".join(str(p) for p in parts), get_settings().overpass_url)
    graph = build_graph(data, name)
    if not graph.edges:
        raise RuntimeError("Extract contains no roads; check the bbox.")
    target = data_dir() / f"{name}.json.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".tmp")
    with gzip.open(temp, "wt", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    temp.replace(target)
    return f"{target} — {len(graph.nodes)} nodes, {len(graph.edges)} edges, OSM data {graph.timestamp}"


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default=settings.osm_region_name)
    parser.add_argument("--bbox", default=settings.osm_region_bbox)
    args = parser.parse_args()
    print(import_region(args.name, args.bbox))


if __name__ == "__main__":
    main()
