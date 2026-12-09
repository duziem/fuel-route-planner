import pytest

from planner.domain.boundary import Boundary
from planner.domain.models import Coordinate

# Two polygons: a 10x10 square with a 2x2 hole in the middle, and a small island to the east.
SQUARE = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]]
HOLE = [[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0], [4.0, 4.0]]
ISLAND = [[20.0, 20.0], [22.0, 20.0], [22.0, 22.0], [20.0, 22.0]]
REGION = Boundary([[SQUARE, HOLE], [ISLAND]])
DIAMOND = Boundary([[[[5.0, 0.0], [10.0, 5.0], [5.0, 10.0], [0.0, 5.0], [5.0, 0.0]]]])


def at(lng: float, lat: float) -> Coordinate:
    return Coordinate(lat=lat, lng=lng)


@pytest.mark.parametrize(
    ("point", "inside"),
    [
        (at(2.0, 2.0), True),
        (at(5.0, 5.0), False),
        (at(4.5, 5.5), False),
        (at(7.0, 5.0), True),
        (at(21.0, 21.0), True),
        (at(15.0, 5.0), False),
        (at(-1.0, 5.0), False),
        (at(11.0, 11.0), False),
        (at(21.0, 30.0), False),
    ],
)
def test_interior_holes_and_islands(point: Coordinate, inside: bool) -> None:
    assert REGION.contains(point) is inside


@pytest.mark.parametrize(
    "point",
    [at(0.0, 5.0), at(10.0, 10.0), at(5.0, 0.0), at(5.0, 4.0), at(4.0, 4.0), at(22.0, 21.0)],
)
def test_points_on_an_edge_or_vertex_count_as_inside(point: Coordinate) -> None:
    assert REGION.contains(point) is True


@pytest.mark.parametrize(
    ("point", "inside"),
    [(at(2.0, 5.0), True), (at(-1.0, 5.0), False), (at(11.0, 5.0), False), (at(5.0, 10.0), True)],
)
def test_rays_through_vertices_are_counted_once(point: Coordinate, inside: bool) -> None:
    assert DIAMOND.contains(point) is inside


def test_concave_polygon() -> None:
    u_shape = Boundary([[[[0, 0], [3, 0], [3, 3], [2, 3], [2, 1], [1, 1], [1, 3], [0, 3]]]])
    assert u_shape.contains(at(0.5, 2.0)) is True
    assert u_shape.contains(at(1.5, 2.0)) is False
    assert u_shape.contains(at(2.5, 2.0)) is True


def test_ring_needs_three_points() -> None:
    with pytest.raises(ValueError, match="ring must be"):
        Boundary([[[[0.0, 0.0], [1.0, 1.0]]]])


def test_empty_boundary_contains_nothing() -> None:
    assert Boundary([]).contains(at(0.0, 0.0)) is False


@pytest.mark.parametrize(
    ("point", "inside"),
    [
        (at(10.4, 5.0), True),
        (at(10.6, 5.0), False),
        (at(5.0, -0.4), True),
        (at(5.0, 4.4), True),
        (at(5.0, 4.6), False),
        # Beyond a corner the distance is to the vertex, not to the edge's extended line.
        (at(10.3, 10.3), True),
        (at(10.4, 10.4), False),
        (at(-0.3, 10.3), True),
    ],
)
def test_edge_tolerance_counts_points_near_an_edge_as_inside(
    point: Coordinate, inside: bool
) -> None:
    region = Boundary([[SQUARE, HOLE]], edge_tolerance=0.5)
    assert region.contains(point) is inside


def test_edge_tolerance_reaches_past_the_bounding_box() -> None:
    region = Boundary([[ISLAND]], edge_tolerance=0.5)
    assert region.contains(at(22.4, 21.0)) is True
    assert region.contains(at(19.7, 19.7)) is True


def test_edge_tolerance_must_be_positive() -> None:
    with pytest.raises(ValueError, match="edge_tolerance must be"):
        Boundary([[SQUARE]], edge_tolerance=0.0)
