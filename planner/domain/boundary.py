"""Point-in-region test for a multipolygon with holes (ray casting, even-odd rule)."""

from collections.abc import Sequence

import numpy as np

from planner.domain.errors import OutOfRangeError
from planner.domain.geo import FloatArray
from planner.domain.models import Coordinate

Ring = Sequence[Sequence[float]]
Polygon = Sequence[Ring]  # exterior ring first, then holes; [lon, lat] like GeoJSON

# Default distance (in degrees, ~0.1 mm) within which a point counts as on an edge.
_EDGE_TOLERANCE = 1e-9
_MIN_RING_POINTS = 3


class Boundary:
    """A region of polygons with holes. Points within `edge_tolerance` degrees of any edge
    count as inside.

    A simplified boundary passes its simplification tolerance here, so every point inside the
    original outline (including the slivers simplification opens between neighbouring
    polygons) is still inside.
    """

    def __init__(
        self, polygons: Sequence[Polygon], edge_tolerance: float = _EDGE_TOLERANCE
    ) -> None:
        if not edge_tolerance > 0:
            raise OutOfRangeError("edge_tolerance", edge_tolerance, "positive")
        self._polygons = tuple(_PreparedPolygon(rings, edge_tolerance) for rings in polygons)

    def contains(self, point: Coordinate) -> bool:
        return any(polygon.contains(point.lng, point.lat) for polygon in self._polygons)


class _PreparedPolygon:
    def __init__(self, rings: Polygon, edge_tolerance: float) -> None:
        self._edges = [_edges(ring) for ring in rings]
        self._tolerance = edge_tolerance
        exterior = self._edges[0]
        self._min_x = exterior[0].min() - edge_tolerance
        self._max_x = exterior[0].max() + edge_tolerance
        self._min_y = exterior[1].min() - edge_tolerance
        self._max_y = exterior[1].max() + edge_tolerance

    def contains(self, x: float, y: float) -> bool:
        if not (self._min_x <= x <= self._max_x and self._min_y <= y <= self._max_y):
            return False
        crossings = 0
        for edges in self._edges:
            if _near_edge(edges, x, y, self._tolerance):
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


def _near_edge(edges: tuple[FloatArray, ...], x: float, y: float, tolerance: float) -> bool:
    """Whether the point is within `tolerance` of any edge, measured to the segment."""
    x1, y1, x2, y2 = edges
    dx, dy = x2 - x1, y2 - y1
    length_squared = dx * dx + dy * dy
    with np.errstate(divide="ignore", invalid="ignore"):
        along = np.where(length_squared > 0, ((x - x1) * dx + (y - y1) * dy) / length_squared, 0.0)
    along = np.clip(along, 0.0, 1.0)
    distances = np.hypot(x - (x1 + along * dx), y - (y1 + along * dy))
    return bool(np.any(distances <= tolerance))
