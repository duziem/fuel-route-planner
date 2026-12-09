"""Distances and line operations on [lon, lat] point arrays (GeoJSON order)."""

import math

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]

EARTH_RADIUS_MILES = 3958.8
MILES_PER_DEGREE = math.radians(1.0) * EARTH_RADIUS_MILES
MAX_LATITUDE = 90.0
MAX_LONGITUDE = 180.0


def haversine_miles(start: FloatArray, end: FloatArray) -> FloatArray:
    """Great-circle distance between matching [lon, lat] rows of two arrays."""
    lon1, lat1 = np.radians(start[..., 0]), np.radians(start[..., 1])
    lon2, lat2 = np.radians(end[..., 0]), np.radians(end[..., 1])
    h = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    # Rounding can push h a hair above 1 for antipodal points.
    distance: FloatArray = 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.minimum(h, 1.0)))
    return distance


def cumulative_miles(points: FloatArray) -> FloatArray:
    """Distance along the line to each point, starting at 0."""
    return np.concatenate(([0.0], np.cumsum(haversine_miles(points[:-1], points[1:]))))


def advancing_points(points: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Drop points that do not move the position along the line (consecutive duplicates).

    Returns the kept points and their cumulative miles, which are strictly increasing.
    """
    miles = cumulative_miles(points)
    keep = np.concatenate(([True], np.diff(miles) > 0))
    return points[keep], miles[keep]


def resample(
    points: FloatArray, cumulative: FloatArray, step: float
) -> tuple[FloatArray, FloatArray]:
    """Points every `step` miles along the line, always including the last point.

    `cumulative` must be strictly increasing. Returns (miles, [lon, lat] samples).
    """
    length = cumulative[-1]
    miles = np.append(np.arange(0.0, length, step), length)
    samples = np.column_stack(
        (np.interp(miles, cumulative, points[:, 0]), np.interp(miles, cumulative, points[:, 1]))
    )
    return miles, samples


def simplify(points: FloatArray, tolerance: float) -> FloatArray:
    """Ramer-Douglas-Peucker in degrees. Iterative, so long routes cannot exhaust the stack.

    Uses the distance to the chord as a segment (not an infinite line), so every dropped point
    stays within `tolerance` of the simplified line, even where the route doubles back.
    """
    keep = np.zeros(len(points), dtype=bool)
    keep[[0, -1]] = True
    pending = [(0, len(points) - 1)]
    while pending:
        first, last = pending.pop()
        if last <= first + 1:
            continue
        distances = _distances_to_segment(points[first + 1 : last], points[first], points[last])
        farthest = int(np.argmax(distances))
        if distances[farthest] > tolerance:
            split = first + 1 + farthest
            keep[split] = True
            pending.extend(((first, split), (split, last)))
    return points[keep]


def _distances_to_segment(points: FloatArray, start: FloatArray, end: FloatArray) -> FloatArray:
    segment = end - start
    length_squared = float(segment @ segment)
    offsets = points - start
    if length_squared == 0.0:
        along = np.zeros(len(points))
    else:
        along = np.clip(offsets @ segment / length_squared, 0.0, 1.0)
    gaps = offsets - along[:, None] * segment
    return np.hypot(gaps[:, 0], gaps[:, 1])
