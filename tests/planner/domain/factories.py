import json
from decimal import Decimal
from pathlib import Path

import numpy as np

from planner.domain.models import Candidate, Coordinate, Route, Station

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ors"


def load_route_points(name: str) -> list[list[float]]:
    body = json.loads((FIXTURES / name).read_text())
    points: list[list[float]] = body["features"][0]["geometry"]["coordinates"]
    return points


def load_route(name: str) -> Route:
    return Route.from_points(load_route_points(name))


def make_station(
    station_id: int,
    price: str | Decimal = "3.000",
    lat: float = 40.0,
    lng: float = -100.0,
) -> Station:
    return Station(
        id=station_id,
        name=f"Station {station_id}",
        address="I-80, EXIT 1",
        city="Somewhere",
        state="NE",
        location=Coordinate(lat=lat, lng=lng),
        price=Decimal(price),
    )


def make_candidate(station_id: int, position: int, price: str | Decimal = "3.000") -> Candidate:
    return Candidate(station=make_station(station_id, price), position=position, offset_miles=0.0)


def synthetic_us_stations(route: Route, count: int = 7_000, seed: int = 7) -> list[Station]:
    """A station set shaped like the real one: most stations spread over the lower 48 and a
    cluster along the route, the way truck stops line the interstates."""
    rng = np.random.default_rng(seed)
    near_route = count // 7
    vertices = route.points[rng.integers(0, len(route.points), near_route)]
    clustered = vertices + rng.uniform(-0.2, 0.2, size=(near_route, 2))
    spread = np.column_stack(
        (
            rng.uniform(-124.0, -67.0, count - near_route),
            rng.uniform(25.0, 49.0, count - near_route),
        )
    )
    lon_lat = np.vstack((clustered, spread))
    prices = rng.uniform(2.7, 6.4, count)
    return [
        make_station(index + 1, f"{price:.3f}", lat=float(lat), lng=float(lon))
        for index, ((lon, lat), price) in enumerate(zip(lon_lat, prices, strict=True))
    ]
