"""Street graph built from an OpenStreetMap extract (Overpass JSON, ODbL)."""

from __future__ import annotations

import gzip
import json
import logging
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .geo import haversine_m, project_on_segment

logger = logging.getLogger("kedergisiz.graph")

CELL_DEG = 0.002  # ~200 m spatial grid cell


@dataclass(frozen=True)
class Edge:
    """One straight piece of an OSM way; direction rules are applied by profiles."""

    a: int
    b: int
    length: float
    tags: dict
    way_id: int


class Graph:
    def __init__(self, name: str, nodes: dict, node_tags: dict, edges: list[Edge], timestamp: str | None):
        self.name = name
        self.nodes: dict[int, tuple[float, float]] = nodes
        self.node_tags: dict[int, dict] = node_tags
        self.edges = edges
        self.timestamp = timestamp
        self.adj: dict[int, list[int]] = defaultdict(list)
        self._grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, e in enumerate(edges):
            self.adj[e.a].append(i)
            self.adj[e.b].append(i)
            (alat, alng), (blat, blng) = nodes[e.a], nodes[e.b]
            for cy in range(_cell(min(alat, blat)), _cell(max(alat, blat)) + 1):
                for cx in range(_cell(min(alng, blng)), _cell(max(alng, blng)) + 1):
                    self._grid[(cy, cx)].append(i)
        used = [nodes[n] for n in self.adj]
        self.bbox = (
            (min(p[0] for p in used), min(p[1] for p in used),
             max(p[0] for p in used), max(p[1] for p in used))
            if used else (0.0, 0.0, 0.0, 0.0)
        )
        self._components: dict[str, dict[int, int]] = {}

    def contains(self, lat: float, lng: float, margin: float = 0.003) -> bool:
        s, w, n, e = self.bbox
        return s - margin <= lat <= n + margin and w - margin <= lng <= e + margin

    def edges_near(self, lat: float, lng: float, radius_m: float) -> list[tuple[float, int, float, tuple]]:
        """[(distance_m, edge_index, t, point)] sorted by distance."""
        reach = int(radius_m / 150) + 1  # a cell is >=150 m wide at these latitudes
        cy, cx = _cell(lat), _cell(lng)
        seen: set[int] = set()
        out = []
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                for i in self._grid.get((cy + dy, cx + dx), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    e = self.edges[i]
                    d, t, p = project_on_segment(lat, lng, self.nodes[e.a], self.nodes[e.b])
                    if d <= radius_m:
                        out.append((d, i, t, p))
        out.sort(key=lambda item: item[0])
        return out

    def components(self, key: str, usable) -> dict[int, int]:
        """Node -> connected component id over edges accepted by `usable` (cached per key)."""
        cached = self._components.get(key)
        if cached is not None:
            return cached
        comp: dict[int, int] = {}
        next_id = 0
        for start in self.adj:
            if start in comp:
                continue
            next_id += 1
            comp[start] = next_id
            stack = [start]
            while stack:
                node = stack.pop()
                for i in self.adj[node]:
                    e = self.edges[i]
                    if not usable(e.tags):
                        continue
                    other = e.b if e.a == node else e.a
                    if other not in comp:
                        comp[other] = next_id
                        stack.append(other)
        self._components[key] = comp
        return comp


def _cell(value: float) -> int:
    return int(value // CELL_DEG)


def build_graph(data: dict, name: str = "region") -> Graph:
    nodes: dict[int, tuple[float, float]] = {}
    node_tags: dict[int, dict] = {}
    ways = []
    for el in data.get("elements", []):
        if el.get("type") == "node":
            nodes[el["id"]] = (el["lat"], el["lon"])
            if el.get("tags"):
                node_tags.setdefault(el["id"], {}).update(el["tags"])
        elif el.get("type") == "way" and (el.get("tags") or {}).get("highway"):
            ways.append(el)
    edges: list[Edge] = []
    for way in ways:
        refs = way.get("nodes", [])
        for a, b in zip(refs, refs[1:]):
            if a == b or a not in nodes or b not in nodes:
                continue
            edges.append(Edge(a, b, haversine_m(*nodes[a], *nodes[b]), way["tags"], way["id"]))
    timestamp = (data.get("osm3s") or {}).get("timestamp_osm_base")
    return Graph(name, nodes, node_tags, edges, timestamp)


def load_graph_file(path: Path) -> Graph:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return build_graph(json.load(fh), name=path.name.split(".")[0])


class GraphRegistry:
    """Loads every extract in a directory; one file per region (city)."""

    def __init__(self) -> None:
        self._cache: dict[Path, tuple[float, Graph]] = {}
        self._lock = threading.Lock()

    def graphs(self, directory: Path) -> list[Graph]:
        if not directory.is_dir():
            return []
        out = []
        with self._lock:
            for path in sorted(directory.glob("*.json*")):
                if path.suffix not in (".json", ".gz"):
                    continue
                mtime = path.stat().st_mtime
                cached = self._cache.get(path)
                if cached is None or cached[0] != mtime:
                    try:
                        graph = load_graph_file(path)
                    except (OSError, ValueError, KeyError) as exc:
                        logger.error("Cannot load OSM extract %s: %s", path.name, exc)
                        continue
                    logger.info("Loaded region %s: %d edges", graph.name, len(graph.edges))
                    cached = (mtime, graph)
                    self._cache[path] = cached
                if cached[1].edges:
                    out.append(cached[1])
        return out


registry = GraphRegistry()
