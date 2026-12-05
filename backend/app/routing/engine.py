"""A* over the street graph with a live obstacle overlay.

Obstacles are applied per request, so a new report changes routes immediately.
Cost = travel_time * penalty + additive costs, hence >= straight_distance / max_speed,
which keeps the A* heuristic admissible.
"""

from __future__ import annotations

import heapq
import itertools
from collections import defaultdict
from dataclasses import dataclass, field

from .geo import haversine_m
from .graph import Graph
from .profiles import (
    CAR_SPEED_KMH,
    WALK_SPEED,
    ObstacleInfo,
    assess_node,
    assess_way,
    car_direction_allowed,
    obstacle_cost,
    usable_for,
)

MAX_SNAP_M = 300.0
AVOID_M = 8.0  # ways this close to a place to be avoided are not used
DETOUR_SNAP_M = 20.0
OBSTACLE_SNAP_M = 20.0
OBSTACLE_TIE_M = 3.0
RELAXED_BLOCK_COST_S = 1800.0
START, GOAL = "S", "G"


@dataclass
class Traversal:
    coords: tuple
    length: float
    tags: dict
    way_id: int
    blockers: list[str]
    obstacles: list[ObstacleInfo]
    known: bool
    duration_s: float
    crossing: bool = False
    kerb: str | None = None


@dataclass
class Path:
    traversals: list[Traversal]
    snap_start_m: float
    snap_goal_m: float
    relaxed: bool = False
    geometry: list = field(default_factory=list)

    @property
    def distance_m(self) -> float:
        return sum(t.length for t in self.traversals)

    @property
    def duration_s(self) -> float:
        return sum(t.duration_s for t in self.traversals)

    @property
    def coverage(self) -> float:
        total = self.distance_m
        return sum(t.length for t in self.traversals if t.known) / total if total else 0.0


class OutOfCoverage(Exception):
    """A point is too far from any usable way in this region."""


def attach_obstacles(graph: Graph, obstacles: list[ObstacleInfo]) -> dict[int, list[tuple[ObstacleInfo, float]]]:
    """Bind each obstacle to the nearest edge(s): edge index -> [(obstacle, position t)]."""
    overlay: dict[int, list] = defaultdict(list)
    for ob in obstacles:
        near = graph.edges_near(ob.latitude, ob.longitude, OBSTACLE_SNAP_M)
        if not near:
            continue
        limit = near[0][0] + OBSTACLE_TIE_M
        for d, index, t, _ in near:
            if d <= limit:
                overlay[index].append((ob, t))
    return overlay


def _snap(graph: Graph, profile: str, origin, destination, banned: set[int] = frozenset()):
    """Pick start/goal projections lying in the same connected component."""
    network = "car" if profile == "car" else "ped"
    network_profile = "car" if profile == "car" else "foot"
    components = graph.components(network, lambda tags: usable_for(network_profile, tags))

    def candidates(point):
        out = []
        for d, index, t, p in graph.edges_near(point[0], point[1], MAX_SNAP_M):
            way = assess_way(profile, graph.edges[index].tags)
            if way.usable and index not in banned:
                out.append((d + (100.0 if way.blockers else 0.0), d, index, t, p))
        out.sort(key=lambda c: c[0])
        best: dict[int, tuple] = {}
        for c in out:
            best.setdefault(components.get(graph.edges[c[2]].a, -1), c)
        return best

    starts, goals = candidates(origin), candidates(destination)
    if not starts or not goals:
        raise OutOfCoverage()
    shared = set(starts) & set(goals)
    if not shared:
        return None
    comp = min(shared, key=lambda k: starts[k][0] + goals[k][0])
    return starts[comp], goals[comp]


def find_path(graph: Graph, profile: str, origin: tuple[float, float], destination: tuple[float, float],
              obstacles: list[ObstacleInfo] | None = None, *, strict: bool = False,
              avoid: list[tuple[float, float]] | None = None) -> Path | None:
    """Barrier-free path if one exists; otherwise the least-bad path flagged `relaxed`.

    Ways passing a place in `avoid` are excluded completely, also from the relaxed search.
    """
    overlay = attach_obstacles(graph, obstacles or [])
    banned = {item[1] for point in avoid or () for item in graph.edges_near(point[0], point[1], AVOID_M)}
    snapped = _snap(graph, profile, origin, destination, banned)
    if snapped is None:
        return None
    if banned:
        usual = _snap(graph, profile, origin, destination)
        # a "detour" that quietly starts or ends somewhere else is not a detour
        if usual and any(snapped[i][1] > usual[i][1] + DETOUR_SNAP_M for i in (0, 1)):
            return None
    for relaxed in (False, True):
        path = _search(graph, profile, snapped, overlay, strict, relaxed, banned)
        if path is not None:
            return path
    return None


def _search(graph: Graph, profile: str, snapped, overlay, strict: bool, relaxed: bool,
            banned: set[int] = frozenset()) -> Path | None:
    start, goal = snapped
    _, start_d, start_edge, start_t, start_point = start
    _, goal_d, goal_edge, goal_t, goal_point = goal
    max_speed = max(CAR_SPEED_KMH.values()) / 3.6 if profile == "car" else WALK_SPEED[profile]

    def coords_of(node):
        if node == START:
            return start_point
        if node == GOAL:
            return goal_point
        return graph.nodes[node]

    def step(index: int, source, target, t_from: float, t_to: float):
        """Cost and record for moving along (part of) an edge, or None if not allowed."""
        if index in banned:
            return None
        edge = graph.edges[index]
        if profile == "car" and not car_direction_allowed(edge.tags, t_to >= t_from):
            return None
        way = assess_way(profile, edge.tags)
        if not way.usable:
            return None
        length = edge.length * abs(t_to - t_from)
        base = length / way.speed
        blockers = list(way.blockers)
        cost = base * way.penalty
        delay = 0.0
        known = way.known
        crossing = edge.tags.get("footway") == "crossing"
        kerb = None
        if target not in (START, GOAL):
            tags = graph.node_tags.get(target, {})
            node = assess_node(profile, tags)
            if not node.usable:
                return None
            blockers += node.blockers
            cost += node.extra_s + node.delay_s
            delay += node.delay_s
            known = known or node.known
            kerb = tags.get("kerb")
            crossing = crossing or tags.get("highway") == "crossing"
        met = []
        lo, hi = min(t_from, t_to), max(t_from, t_to)
        for ob, t in overlay.get(index, ()):
            if not lo - 0.02 <= t <= hi + 0.02:
                continue
            hard, extra = obstacle_cost(profile, ob, strict)
            if hard:
                blockers.append(f"obstacle:{ob.id}")
            cost += extra
            met.append(ob)
        if blockers:
            if not relaxed:
                return None
            cost += RELAXED_BLOCK_COST_S * len(blockers) + base * 10
        record = Traversal(
            coords=(coords_of(source), coords_of(target)), length=length, tags=edge.tags, way_id=edge.way_id,
            blockers=blockers, obstacles=met, known=known, duration_s=base + delay, crossing=crossing, kerb=kerb,
        )
        return cost, record

    def neighbours(node):
        if node == START:
            e = graph.edges[start_edge]
            yield start_edge, e.a, start_t, 0.0
            yield start_edge, e.b, start_t, 1.0
            if goal_edge == start_edge:
                yield start_edge, GOAL, start_t, goal_t
            return
        for index in graph.adj.get(node, ()):
            e = graph.edges[index]
            if e.a == node:
                yield index, e.b, 0.0, 1.0
            else:
                yield index, e.a, 1.0, 0.0
        g = graph.edges[goal_edge]
        if node == g.a:
            yield goal_edge, GOAL, 0.0, goal_t
        if node == g.b:
            yield goal_edge, GOAL, 1.0, goal_t

    def heuristic(node):
        return haversine_m(*coords_of(node), *goal_point) / max_speed

    counter = itertools.count()
    queue = [(heuristic(START), next(counter), 0.0, START)]
    best = {START: 0.0}
    came: dict = {}
    done = set()
    while queue:
        _, _, cost, node = heapq.heappop(queue)
        if node in done:
            continue
        if node == GOAL:
            break
        done.add(node)
        for index, target, t_from, t_to in neighbours(node):
            if target in done:
                continue
            result = step(index, node, target, t_from, t_to)
            if result is None:
                continue
            total = cost + result[0]
            if total < best.get(target, float("inf")):
                best[target] = total
                came[target] = (node, result[1])
                heapq.heappush(queue, (total + heuristic(target), next(counter), total, target))
    if GOAL not in came:
        return None
    records = []
    node = GOAL
    while node != START:
        node, record = came[node]
        records.append(record)
    records.reverse()
    records = [r for r in records if r.length > 0.05 or r.blockers or r.obstacles]
    geometry = [list(start_point)]
    for r in records:
        geometry.append(list(r.coords[1]))
    if len(geometry) == 1:
        geometry.append(list(goal_point))
    return Path(traversals=records, snap_start_m=start_d, snap_goal_m=goal_d,
                relaxed=any(r.blockers for r in records), geometry=geometry)
