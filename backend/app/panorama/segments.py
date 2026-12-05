"""Cut a route into stations along its real geometry.

A station ends only where something real changes: the instruction step, the OSM way, the kind of
way (crossing, steps), a junction or a turn. Nothing is cut at a fixed length.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from weakref import WeakKeyDictionary

from ..routing.geo import bearing_deg, haversine_m
from ..routing.graph import Graph

TURN_DEG = 35.0
SLIVER_M = 3.0
MATCH_M = 2.0
MATCH_DEG = 20.0

_node_index: "WeakKeyDictionary[Graph, dict]" = WeakKeyDictionary()


def angle_between(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def axis_angle(a: float, b: float) -> float:
    """Angle between two lines, ignoring direction (0..90)."""
    d = angle_between(a, b)
    return min(d, 180 - d)


@dataclass(frozen=True)
class Piece:
    """One straight bit of the route geometry and what the street data says about it."""

    a: tuple
    b: tuple
    leg: int
    way_id: int | None
    kind: str
    name: str | None
    junction_before: bool
    tags: dict = field(default_factory=dict, compare=False, hash=False)
    node_tags: dict = field(default_factory=dict, compare=False, hash=False)  # of the node at `a`


def way_kind(tags: dict) -> str:
    highway = tags.get("highway")
    if highway == "steps":
        return "лестница"
    if tags.get("footway") == "crossing":
        return "пешеходный переход"
    if tags.get("footway") == "sidewalk":
        return "тротуар"
    if highway in ("footway", "path", "pedestrian", "cycleway", "corridor"):
        return "пешеходная дорожка"
    return "проезжая улица или проезд"


def _match(graphs: list[Graph], a: tuple, b: tuple):
    """(graph, edge) lying under the piece a-b, or None."""
    middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    bearing = bearing_deg(a, b)
    for graph in graphs:
        for _, index, _, _ in graph.edges_near(middle[0], middle[1], MATCH_M):
            edge = graph.edges[index]
            if axis_angle(bearing, bearing_deg(graph.nodes[edge.a], graph.nodes[edge.b])) <= MATCH_DEG:
                return graph, edge
    return None


def _node_at(graphs: list[Graph], point: tuple):
    """(graph, node id) of the OSM node exactly at this point, if any."""
    for graph in graphs:
        index = _node_index.get(graph)
        if index is None:
            index = _node_index[graph] = {(round(p[0], 7), round(p[1], 7)): n for n, p in graph.nodes.items()}
        node = index.get((round(point[0], 7), round(point[1], 7)))
        if node is not None:
            yield graph, node


def _is_junction(graphs: list[Graph], point: tuple) -> bool:
    return any(len(graph.adj.get(node, ())) >= 3 for graph, node in _node_at(graphs, point))


def _node_tags(graphs: list[Graph], point: tuple) -> dict:
    return next((graph.node_tags[node] for graph, node in _node_at(graphs, point) if graph.node_tags.get(node)), {})


def pieces_of(legs: list[list], graphs: list[Graph]) -> list[Piece]:
    out = []
    for number, geometry in enumerate(legs):
        points = [tuple(p) for p in geometry]
        for a, b in zip(points, points[1:]):
            if haversine_m(*a, *b) < 0.05:
                continue
            found = _match(graphs, a, b)
            tags = found[1].tags if found else {}
            out.append(Piece(
                a, b, number, found[1].way_id if found else None,
                way_kind(tags) if found else "участок без сопоставления с OSM",
                tags.get("name:ru") or tags.get("name"), _is_junction(graphs, a), tags, _node_tags(graphs, a)))
    return out


def _boundary(previous: Piece, piece: Piece) -> str | None:
    """Why a new station starts at `piece`, or None to continue the current one."""
    if piece.leg != previous.leg:
        return "новый шаг инструкции"
    if piece.kind != previous.kind:
        return f"начинается: {piece.kind}"
    if angle_between(bearing_deg(previous.a, previous.b), bearing_deg(piece.a, piece.b)) > TURN_DEG:
        return "поворот"
    if piece.junction_before:
        return "перекрёсток или примыкание"
    if piece.way_id != previous.way_id:
        return "другая линия OSM"
    return None


def _length(group: list[Piece]) -> float:
    return sum(haversine_m(*p.a, *p.b) for p in group)


def group_pieces(pieces: list[Piece]) -> list[tuple[str, list[Piece]]]:
    """[(why it starts here, consecutive pieces)] covering the route in order, without gaps."""
    groups: list[tuple[str, list[Piece]]] = []
    for piece in pieces:
        reason = "начало маршрута" if not groups else _boundary(groups[-1][1][-1], piece)
        if reason is None:
            groups[-1][1].append(piece)
        else:
            groups.append((reason, [piece]))
    merged: list[tuple[str, list[Piece]]] = []
    for reason, group in groups:
        if merged and _length(group) < SLIVER_M:
            last = merged[-1][1][-1]
            # A sliver between two junction nodes is not a place of its own.
            if (last.leg == group[0].leg and last.kind == group[0].kind and
                    angle_between(bearing_deg(last.a, last.b), bearing_deg(group[0].a, group[0].b)) <= TURN_DEG):
                merged[-1][1].extend(group)
                continue
        merged.append((reason, group))
    return merged
