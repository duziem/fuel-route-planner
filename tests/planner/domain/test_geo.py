import itertools
import math

import numpy as np
import pytest

from planner.domain.geo import (
    EARTH_RADIUS_MILES,
    MILES_PER_DEGREE,
    advancing_points,
    cumulative_miles,
    haversine_miles,
    resample,
    simplify,
)


def test_one_degree_of_latitude_is_the_arc_length_on_the_earth_radius() -> None:
    distance = haversine_miles(np.array([-100.0, 40.0]), np.array([-100.0, 41.0]))
    assert float(distance) == pytest.approx(EARTH_RADIUS_MILES * math.pi / 180)
    assert pytest.approx(69.0941, abs=1e-4) == MILES_PER_DEGREE


def test_equator_to_pole_is_a_quarter_circumference() -> None:
    distance = haversine_miles(np.array([0.0, 0.0]), np.array([0.0, 90.0]))
    assert float(distance) == pytest.approx(math.pi * EARTH_RADIUS_MILES / 2)


def test_new_york_to_los_angeles_great_circle() -> None:
    distance = haversine_miles(np.array([-74.0060, 40.7128]), np.array([-118.2437, 34.0522]))
    assert float(distance) == pytest.approx(2445.6, abs=1.0)


def test_antipodal_points_do_not_produce_nan() -> None:
    distance = haversine_miles(np.array([0.0, 0.0]), np.array([180.0, 0.0]))
    assert float(distance) == pytest.approx(math.pi * EARTH_RADIUS_MILES)


def test_cumulative_miles_starts_at_zero_and_adds_segments() -> None:
    points = np.array([[-100.0, 40.0], [-100.0, 41.0], [-100.0, 42.0]])
    assert cumulative_miles(points) == pytest.approx([0.0, MILES_PER_DEGREE, 2 * MILES_PER_DEGREE])


def test_advancing_points_drops_consecutive_duplicates_only() -> None:
    points = np.array([[0.0, 0.0], [0.0, 0.0], [0.0, 1.0], [0.0, 1.0], [0.0, 0.0]])
    kept, miles = advancing_points(points)
    assert kept.tolist() == [[0.0, 0.0], [0.0, 1.0], [0.0, 0.0]]
    assert miles == pytest.approx([0.0, MILES_PER_DEGREE, 2 * MILES_PER_DEGREE])


def test_advancing_points_keeps_cumulative_miles_strictly_increasing() -> None:
    # A step far below float resolution at this distance does not advance the position.
    points = np.array([[0.0, 0.0], [0.0, 30.0], [1e-15, 30.0], [0.0, 31.0]])
    kept, miles = advancing_points(points)
    assert len(kept) == 3
    assert np.all(np.diff(miles) > 0)


def test_resample_includes_the_final_point_and_is_strictly_increasing() -> None:
    points = np.array([[-100.0, 40.0], [-100.0, 41.0]])
    miles, samples = resample(points, cumulative_miles(points), step=0.5)
    assert miles[0] == 0.0
    assert miles[-1] == pytest.approx(MILES_PER_DEGREE)
    assert np.all(np.diff(miles) > 0)
    assert np.diff(miles)[:-1] == pytest.approx(0.5)
    assert samples[0].tolist() == [-100.0, 40.0]
    assert samples[-1].tolist() == pytest.approx([-100.0, 41.0])
    assert samples[1, 1] == pytest.approx(40.0 + 0.5 / MILES_PER_DEGREE)


def test_resample_of_a_line_shorter_than_the_step_keeps_both_ends() -> None:
    points = np.array([[-100.0, 40.0], [-100.0, 40.001]])
    miles, samples = resample(points, cumulative_miles(points), step=0.5)
    assert len(miles) == 2
    assert samples.tolist() == [[-100.0, 40.0], [-100.0, 40.001]]


def test_resample_when_the_length_is_a_multiple_of_the_step() -> None:
    points = np.array([[0.0, 0.0], [0.0, 1.0]])
    cumulative = np.array([0.0, 1.5])
    miles, _ = resample(points, cumulative, step=0.5)
    assert miles.tolist() == [0.0, 0.5, 1.0, 1.5]


def test_simplify_keeps_endpoints_and_drops_collinear_points() -> None:
    points = np.array([[0.0, 0.0], [1.0, 1.0], [2.0, 2.0], [3.0, 3.0]])
    assert simplify(points, tolerance=1e-9).tolist() == [[0.0, 0.0], [3.0, 3.0]]


def test_simplify_keeps_points_beyond_the_tolerance() -> None:
    points = np.array([[0.0, 0.0], [1.0, 0.002], [2.0, 0.0], [3.0, 0.0004], [4.0, 0.0]])
    assert simplify(points, tolerance=0.001).tolist() == [
        [0.0, 0.0],
        [1.0, 0.002],
        [2.0, 0.0],
        [4.0, 0.0],
    ]


def test_simplify_measures_distance_to_the_segment_not_the_infinite_line() -> None:
    # The middle point lies on the extension of the chord, far beyond its end.
    points = np.array([[0.0, 0.0], [5.0, 0.0], [1.0, 0.0]])
    assert simplify(points, tolerance=0.1).tolist() == points.tolist()


def test_simplify_handles_a_closed_loop() -> None:
    points = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]])
    simplified = simplify(points, tolerance=0.01)
    assert simplified[0].tolist() == simplified[-1].tolist() == [0.0, 0.0]
    assert len(simplified) == 5


def test_simplify_two_points_is_unchanged() -> None:
    points = np.array([[0.0, 0.0], [1.0, 1.0]])
    assert simplify(points, tolerance=1.0).tolist() == points.tolist()


def test_simplify_respects_the_tolerance_on_a_long_wiggly_line() -> None:
    count = 35_000
    rng = np.random.default_rng(3)
    lon = np.linspace(-120.0, -75.0, count)
    lat = 38.0 + 2.0 * np.sin(np.linspace(0.0, 40.0, count)) + rng.normal(0.0, 0.0003, count)
    points = np.column_stack((lon, lat))
    tolerance = 0.0005

    simplified = simplify(points, tolerance)

    assert simplified[0].tolist() == points[0].tolist()
    assert simplified[-1].tolist() == points[-1].tolist()
    assert 2 < len(simplified) < count
    _assert_within_tolerance(points, simplified, tolerance)


def _assert_within_tolerance(points: np.ndarray, kept: np.ndarray, tolerance: float) -> None:
    index_of = {tuple(point): i for i, point in enumerate(points.tolist())}
    kept_index = [index_of[tuple(point)] for point in kept.tolist()]
    for first, last in itertools.pairwise(kept_index):
        start, end = points[first], points[last]
        between = points[first + 1 : last]
        segment = end - start
        t = np.clip((between - start) @ segment / (segment @ segment), 0.0, 1.0)
        distances = np.hypot(*(between - (start + t[:, None] * segment)).T)
        assert (distances <= tolerance).all()
