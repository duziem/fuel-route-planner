import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from django.conf import settings

from planner.domain.boundary import Boundary
from planner.domain.models import Coordinate
from planner.infrastructure.usa_boundary import BoundaryFileError, load_boundary

BOUNDARY_FILE = settings.DATA_DIR / "us_boundary.geojson"


@pytest.fixture(scope="module")
def usa() -> Boundary:
    return load_boundary(BOUNDARY_FILE)


@pytest.fixture(scope="module")
def feature() -> dict[str, Any]:
    with BOUNDARY_FILE.open(encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)
    return data


@pytest.mark.parametrize(
    ("lat", "lng"),
    [
        (39.0, -98.0),  # Kansas
        (61.2181, -149.9003),  # Anchorage
        (21.3069, -157.8583),  # Honolulu
        (38.8977, -77.0365),  # Washington, DC
        (24.5551, -81.7800),  # Key West
        (42.3285, -83.0441),  # Detroit riverfront
        (48.9852, -123.0627),  # Point Roberts, WA
        (52.8333, 173.1700),  # Attu, west of the antimeridian
        (47.6062, -122.3321),  # Seattle
        (25.7617, -80.1918),  # Miami
        (44.9778, -93.2650),  # Minneapolis
    ],
)
def test_places_in_the_states_and_dc_are_inside(usa: Boundary, lat: float, lng: float) -> None:
    assert usa.contains(Coordinate(lat, lng))


@pytest.mark.parametrize(
    ("lat", "lng"),
    [
        (43.6532, -79.3832),  # Toronto
        (42.3017, -83.0300),  # Windsor, Ontario
        (32.5149, -117.0382),  # Tijuana
        (25.0, -90.0),  # Gulf of Mexico
        (18.4655, -66.1057),  # San Juan, Puerto Rico
        (13.4443, 144.7937),  # Guam
        (49.2827, -123.1207),  # Vancouver
        (19.4326, -99.1332),  # Mexico City
        (51.5074, -0.1278),  # London
    ],
)
def test_places_outside_are_outside(usa: Boundary, lat: float, lng: float) -> None:
    assert not usa.contains(Coordinate(lat, lng))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ((40.0, -102.05), (40.0, -95.31)),  # Kansas / Nebraska
        ((41.0, -111.05), (41.0, -104.05)),  # Utah and Colorado / Wyoming
        ((37.0, -109.04), (37.0, -94.62)),  # Four Corners to Oklahoma / Kansas
        ((41.0, -104.05), (49.0, -104.05)),  # Wyoming and South Dakota, Montana / North Dakota
        ((37.0, -114.05), (42.0, -114.04)),  # Nevada / Utah
        ((39.72, -80.52), (39.72, -75.79)),  # Mason-Dixon line
    ],
)
def test_points_on_shared_state_borders_are_inside(
    usa: Boundary, start: tuple[float, float], end: tuple[float, float]
) -> None:
    # Each state is simplified on its own, which opens slivers along shared borders.
    steps = np.linspace(0.0, 1.0, 2_000)[1:-1]
    lats = start[0] + steps * (end[0] - start[0])
    lngs = start[1] + steps * (end[1] - start[1])
    outside = [
        (round(lat, 4), round(lng, 4))
        for lat, lng in zip(lats.tolist(), lngs.tolist(), strict=True)
        if not usa.contains(Coordinate(lat, lng))
    ]
    assert outside == []


def test_gaps_between_neighbouring_simplified_states_are_inside(
    usa: Boundary, feature: dict[str, Any]
) -> None:
    # Along the Mississippi, the midpoint between a vertex of one state's ring and the nearest
    # point of a neighbour's ring lies in the sliver that separate simplification opens.
    tolerance = feature["properties"]["edge_tolerance_degrees"]
    west, south, east, north = -92.0, 29.0, -88.0, 40.0
    rings = [
        np.asarray(polygon[0], dtype=np.float64) for polygon in feature["geometry"]["coordinates"]
    ]
    rings = [
        ring
        for ring in rings
        if (
            (ring[:, 0] >= west)
            & (ring[:, 0] <= east)
            & (ring[:, 1] >= south)
            & (ring[:, 1] <= north)
        ).any()
    ]
    midpoints = []
    for index, ring in enumerate(rings):
        inside_box = (
            (ring[:, 0] >= west)
            & (ring[:, 0] <= east)
            & (ring[:, 1] >= south)
            & (ring[:, 1] <= north)
        )
        vertices = ring[inside_box]
        for other in rings[:index] + rings[index + 1 :]:
            nearest, gap = _nearest_on_ring(vertices, other)
            across = (gap > 1e-7) & (gap < 3 * tolerance)
            midpoints.extend((vertices[across] + nearest[across]) / 2)
    assert len(midpoints) > 100
    outside = [(lat, lng) for lng, lat in midpoints if not usa.contains(Coordinate(lat, lng))]
    assert outside == []


def _nearest_on_ring(points: np.ndarray, ring: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    starts, deltas = ring[:-1], ring[1:] - ring[:-1]
    lengths = np.maximum((deltas**2).sum(axis=1), 1e-30)
    offsets = points[:, None, :] - starts[None]
    along = np.clip((offsets * deltas[None]).sum(axis=2) / lengths[None], 0.0, 1.0)
    projected = starts[None] + along[..., None] * deltas[None]
    distances = np.hypot(*(points[:, None, :] - projected).transpose(2, 0, 1))
    closest = distances.argmin(axis=1)
    rows = np.arange(len(points))
    return projected[rows, closest], distances[rows, closest]


def test_file_is_a_valid_multipolygon_of_closed_counter_clockwise_rings(
    feature: dict[str, Any],
) -> None:
    assert feature["type"] == "Feature"
    assert feature["geometry"]["type"] == "MultiPolygon"
    assert feature["properties"]["edge_tolerance_degrees"] > 0
    polygons = feature["geometry"]["coordinates"]
    assert len(polygons) > 50
    for polygon in polygons:
        assert len(polygon) == 1
        ring = np.asarray(polygon[0], dtype=np.float64)
        assert len(ring) >= 4
        assert (ring[0] == ring[-1]).all()
        assert (np.abs(ring[:, 0]) <= 180).all()
        assert (np.abs(ring[:, 1]) <= 90).all()
        x, y = ring[:, 0], ring[:, 1]
        assert float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1])) > 0


def test_loading_rejects_other_geometry(tmp_path: Path) -> None:
    path = tmp_path / "point.geojson"
    path.write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {"edge_tolerance_degrees": 0.001},
                "geometry": {"type": "Point", "coordinates": [0, 0]},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(BoundaryFileError, match="MultiPolygon"):
        load_boundary(path)


@pytest.mark.parametrize("content", ["not json", "[]", '{"type": "Feature"}'])
def test_loading_rejects_malformed_files(tmp_path: Path, content: str) -> None:
    path = tmp_path / "bad.geojson"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(BoundaryFileError, match=r"bad\.geojson"):
        load_boundary(path)


def test_loading_rejects_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(BoundaryFileError, match=r"missing\.geojson"):
        load_boundary(tmp_path / "missing.geojson")
