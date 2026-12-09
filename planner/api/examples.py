"""A real response, shortened only in its route line, for the OpenAPI documentation.

Chicago to Buffalo crosses Ontario; 544.91 miles need 44.91 miles of range beyond the full
tank: 4.491 gal x $3.059 = $13.74.
"""

_STOP = {
    "sequence": 1,
    "station_id": 5691,
    "name": "Pilot Travel Center #666",
    "address": "I-94, EXIT 30",
    "city": "Benton Harbor",
    "state": "MI",
    "lat": 42.11671,
    "lng": -86.45419,
    "route_mile": 96.5,
    "offset_miles": 2.86,
    "price_per_gallon": "3.059",
    "gallons": "4.491",
    "cost": "13.74",
}


def _point(lng: float, lat: float, **properties: object) -> dict[str, object]:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lng, lat]},
        "properties": properties,
    }


ROUTE_PLAN_EXAMPLE = {
    "start": {
        "query": "Chicago, IL",
        "label": "Chicago, IL",
        "lat": 41.85003,
        "lng": -87.65005,
        "resolved_by": "gazetteer",
    },
    "finish": {
        "query": "Buffalo, NY",
        "label": "Buffalo, NY",
        "lat": 42.88645,
        "lng": -78.87837,
        "resolved_by": "gazetteer",
    },
    "route": {"distance_miles": 544.9, "duration_hours": 10.5},
    "fuel_stops": [_STOP],
    "summary": {
        "total_fuel_cost": "13.74",
        "total_gallons_purchased": "4.491",
        "total_gallons_consumed": "54.491",
        "starting_fuel_gallons": "50.000",
        "stops": 1,
        "assumptions": {
            "max_range_miles": 500,
            "mpg": 10,
            "starting_fuel": "full_tank",
            "corridor_miles": 5.0,
            "station_location_precision": "city_centroid",
            "detours_to_stations_modelled": False,
            "station_countries": ["US"],
            "stop_cost_for_planning": "20.00",
        },
    },
    "map": {
        "url": "https://api.example.com/api/v1/route-plan/map/"
        "?start=Chicago%2C+IL&finish=Buffalo%2C+NY",
        "geojson": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-87.6501, 41.85003], [-87.64998, 41.8526]],
                    },
                    "properties": {"kind": "route", "distance_miles": 544.9},
                },
                _point(-87.65005, 41.85003, kind="start", label="Chicago, IL"),
                _point(-78.87837, 42.88645, kind="finish", label="Buffalo, NY"),
                _point(
                    -86.45419,
                    42.11671,
                    kind="fuel_stop",
                    sequence=1,
                    station_id=5691,
                    name="Pilot Travel Center #666",
                    city="Benton Harbor",
                    state="MI",
                    route_mile=96.5,
                    price_per_gallon="3.059",
                    gallons="4.491",
                    cost="13.74",
                ),
            ],
        },
    },
    "meta": {
        "routing_provider": "openrouteservice",
        "routing_profile": "driving-hgv",
        "avoid": ["ferries"],
        "external_calls": 1,
        "cache": "miss",
        "computed_in_ms": 2140,
    },
}
