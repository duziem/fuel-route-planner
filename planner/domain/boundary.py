"""Point-in-region test for a multipolygon with holes (ray casting, even-odd rule)."""

from collections.abc import Sequence

import numpy as np

from planner.domain.errors import OutOfRangeError
from planner.domain.geo import FloatArray
from planner.domain.models import Coordinate

Ring = Sequence[Sequence[float]]
Polygon = Sequence[Ring]  # exterior ring first, then holes; [lon, lat] like GeoJSON

# Points this close to an edge (in degrees, ~0.1 mm) count as on it.
_EDGE_TOLERANCE = 1e-9
_MIN_RING_POINTS = 3


class Boundary:
    """A region of polygons with holes. Points on any edge count as inside."""

    def __init__(self, polygons: Sequence[Polygon]) -> None:
        self._polygons = tuple(_PreparedPolygon(rings) for rings in polygons)

    def contains(self, point: Coordinate) -> bool:
        return any(polygon.contains(point.lng, point.lat) for polygon in self._polygons)


class _PreparedPolygon:
    def __init__(self, rings: Polygon) -> None:
        self._edges = [_edges(ring) for ring in rings]
        exterior = self._edges[0]
        self._min_x, self._max_x = exterior[0].min(), exterior[0].max()
        self._min_y, self._max_y = exterior[1].min(), exterior[1].max()

    def contains(self, x: float, y: float) -> bool:
        if not (self._min_x <= x <= self._max_x and self._min_y <= y <= self._max_y):
            return False
        crossings = 0
        for edges in self._edges:
            if _on_edge(edges, x, y):
                return True
            crossings += _crossings(edges, x, y)
        return crossings % 2 == 1


def _edges(ring: Ring) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:
    """Edge start and end coordinates (x1, y1, x2, y2); open or closed rings both work."""
    points = np.asarray(ring, dtype=np.float64)
    if points.shape[1:] != (2,) or len(points) < _MIN_RING_POINTS:
        raise OutOfRangeError("ring", ring, "three or more [lon, lat] points")
    following = np.roll(points, -1, axis=0)
    return points[:, 0], points[:, 1], following[:, 0], following[:, 1]


def _crossings(edges: tuple[FloatArray, ...], x: float, y: float) -> int:
    """Edges crossed by a ray from the point towards +x. Each edge is half-open in y, so a
    ray through a vertex counts once."""
    x1, y1, x2, y2 = edges
    spans = (y1 > y) != (y2 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        crossing_x = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
    return int(np.count_nonzero(spans & (x < crossing_x)))


def _on_edge(edges: tuple[FloatArray, ...], x: float, y: float) -> bool:
    x1, y1, x2, y2 = edges
    dx, dy = x2 - x1, y2 - y1
    length = np.hypot(dx, dy)
    distance_to_line = np.abs(dx * (y - y1) - dy * (x - x1))
    within_box = (
        (np.minimum(x1, x2) - _EDGE_TOLERANCE <= x)
        & (x <= np.maximum(x1, x2) + _EDGE_TOLERANCE)
        & (np.minimum(y1, y2) - _EDGE_TOLERANCE <= y)
        & (y <= np.maximum(y1, y2) + _EDGE_TOLERANCE)
    )
    return bool(np.any(within_box & (distance_to_line <= _EDGE_TOLERANCE * length)))
