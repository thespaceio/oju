"""Small geometry helpers: distance, point in polygon, line simplification.

Everything here is plain Python so the pipeline has no compiled dependencies.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

EARTH_KM = 6371.0088
# Generous box around Nigeria, used to drop obviously foreign points early.
NIGERIA_BBOX = (2.6, 4.2, 14.7, 13.95)  # west, south, east, north


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(a)))


def in_bbox(lat: float, lon: float, bbox=NIGERIA_BBOX) -> bool:
    w, s, e, n = bbox
    return w <= lon <= e and s <= lat <= n


def _ring_contains(ring: Sequence[Sequence[float]], x: float, y: float) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y):
            cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < cross:
                inside = not inside
        j = i
    return inside


def polygon_contains(polygon: Sequence, lon: float, lat: float) -> bool:
    """polygon is a GeoJSON Polygon coordinate array: [outer, hole, hole...]."""
    if not polygon or not _ring_contains(polygon[0], lon, lat):
        return False
    return not any(_ring_contains(hole, lon, lat) for hole in polygon[1:])


def geometry_contains(geometry: dict, lon: float, lat: float) -> bool:
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if kind == "Polygon":
        return polygon_contains(coords, lon, lat)
    if kind == "MultiPolygon":
        return any(polygon_contains(p, lon, lat) for p in coords)
    return False


def geometry_bbox(geometry: dict) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []

    def walk(node):
        if node and isinstance(node[0], (int, float)):
            xs.append(node[0])
            ys.append(node[1])
        else:
            for child in node:
                walk(child)

    walk(geometry.get("coordinates") or [])
    return (min(xs), min(ys), max(xs), max(ys))


class StateLocator:
    """Finds which state a coordinate falls in.

    With boundaries it uses point in polygon (bbox prefilter). Without them it
    falls back to the nearest state capital and says so through `exact`.
    """

    def __init__(self, states: Iterable[dict], boundaries: dict | None = None):
        self.states = list(states)
        self.shapes: list[tuple[str, tuple, dict]] = []
        if boundaries:
            for feature in boundaries.get("features", []):
                code = (feature.get("properties") or {}).get("code")
                geom = feature.get("geometry")
                if code and geom:
                    self.shapes.append((code, geometry_bbox(geom), geom))

    @property
    def exact(self) -> bool:
        return bool(self.shapes)

    def locate(self, lat: float, lon: float, max_fallback_km: float = 250.0) -> str | None:
        if self.shapes:
            for code, (w, s, e, n), geom in self.shapes:
                if w <= lon <= e and s <= lat <= n and geometry_contains(geom, lon, lat):
                    return code
            return None
        if not in_bbox(lat, lon):
            return None
        best, best_d = None, float("inf")
        for st in self.states:
            d = haversine_km(lat, lon, st["lat"], st["lon"])
            if d < best_d:
                best, best_d = st["code"], d
        return best if best_d <= max_fallback_km else None


def _perp_distance(p, a, b) -> float:
    (x, y), (x1, y1), (x2, y2) = p, a, b
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(x - x1, y - y1)
    t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))


def simplify_line(points: list, tolerance: float) -> list:
    """Douglas-Peucker, iterative so long rings don't hit the recursion limit."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        start, end = stack.pop()
        best_i, best_d = -1, 0.0
        for i in range(start + 1, end):
            d = _perp_distance(points[i], points[start], points[end])
            if d > best_d:
                best_i, best_d = i, d
        if best_d > tolerance and best_i > 0:
            keep[best_i] = True
            stack.append((start, best_i))
            stack.append((best_i, end))
    return [p for p, k in zip(points, keep) if k]


def simplify_geometry(geometry: dict, tolerance: float, digits: int = 4) -> dict:
    def ring(r):
        out = simplify_line([(round(x, digits), round(y, digits)) for x, y, *_ in r], tolerance)
        if len(out) < 4:  # keep tiny rings valid rather than dropping islands
            out = [(round(x, digits), round(y, digits)) for x, y, *_ in r]
        if out[0] != out[-1]:
            out.append(out[0])
        return [list(p) for p in out]

    kind = geometry["type"]
    if kind == "Polygon":
        return {"type": kind, "coordinates": [ring(r) for r in geometry["coordinates"]]}
    if kind == "MultiPolygon":
        return {"type": kind, "coordinates": [[ring(r) for r in poly] for poly in geometry["coordinates"]]}
    raise ValueError(f"unsupported geometry {kind}")
