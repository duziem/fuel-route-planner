from planner.application.ports import PlanKey, RoutingProfile
from planner.domain.models import Coordinate

ORS = RoutingProfile("openrouteservice", "driving-hgv", ("ferries",), 5000)


def key(start: Coordinate, finish: Coordinate) -> PlanKey:
    return PlanKey(ORS, start, finish, dataset_checksum="abc", settings_fingerprint="def")


def test_coordinates_are_rounded_to_four_decimals() -> None:
    plan_key = key(Coordinate(41.878_649, -87.635_851), Coordinate(34.052_25, -118.243_75))
    assert plan_key.start == Coordinate(41.8786, -87.6359)
    assert plan_key.finish.lat == round(34.052_25, 4)
    assert plan_key.finish.lng == round(-118.243_75, 4)


def test_points_within_rounding_share_a_key() -> None:
    finish = Coordinate(34.0522, -118.2437)
    assert key(Coordinate(41.87861, -87.63589), finish) == key(
        Coordinate(41.87859, -87.63591), finish
    )


def test_negative_zero_is_normalised() -> None:
    plan_key = key(Coordinate(-0.00001, -0.00002), Coordinate(1.0, 1.0))
    assert str(plan_key.start.lat) == "0.0"
    assert str(plan_key.start.lng) == "0.0"
