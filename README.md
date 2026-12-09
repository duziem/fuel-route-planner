# Fuel Route Planner API

A Django API that takes a start and finish in the USA and returns the driving route, a map,
the cost-optimal fuel stops for a truck with a 500-mile range at 10 mpg, and the money spent on
fuel. Prices come from the supplied OPIS truck-stop list. Routing uses the free OSRM demo
server (no key) or openrouteservice. An uncached request makes **one** routing call; a cached
one makes none.

## Quick start

Requires Python 3.14 and `make` (macOS or Linux).

```sh
make setup              # create .venv and install the locked dependencies
cp .env.example .env    # routes with the public OSRM demo server, no key needed
make load-data          # create the SQLite tables and load stations and places (~1 s)
make run                # development server on http://127.0.0.1:8000 (DEBUG on)
```

Then open:

- <http://127.0.0.1:8000/api/v1/route-plan/?start=Chicago,%20IL&finish=Los%20Angeles,%20CA>
- `map.url` from the response, to see the route and stops on a map;
- <http://127.0.0.1:8000/api/docs/> for the OpenAPI docs.

`.env` is needed: without it routing defaults to openrouteservice, and the server refuses to
start until `ORS_API_KEY` is set. `make help` lists every target.

## API

| Path | Purpose |
|---|---|
| `GET /api/v1/route-plan/?start=…&finish=…` | The plan as JSON |
| `GET /api/v1/route-plan/map/?start=…&finish=…` | The same plan on a Leaflet/OpenStreetMap page (the JSON's `map.url`) |
| `GET /api/schema/`, `GET /api/docs/` | OpenAPI 3 schema and Swagger UI |
| `GET /healthz` | Readiness: 200 with the station count once data is loaded, 503 before |

A location is `lat,lng`, `City, ST` / `City, State Name` (resolved offline), or other text,
which needs the fallback geocoder (set `ORS_API_KEY`).

Example: `Chicago, IL` → `Los Angeles, CA`, shortened (4 stops, one shown; GeoJSON trimmed):

```json
{
  "start": {"query": "Chicago, IL", "label": "Chicago, IL", "lat": 41.85003, "lng": -87.65005, "resolved_by": "gazetteer"},
  "finish": {"query": "Los Angeles, CA", "label": "Los Angeles, CA", "lat": 34.05223, "lng": -118.24368, "resolved_by": "gazetteer"},
  "route": {"distance_miles": 2015.9, "duration_hours": 35.4},
  "fuel_stops": [
    {"sequence": 1, "station_id": 69840, "name": "KUM & GO #0370", "address": "I-80, EXIT 439 & SR-370",
     "city": "Gretna", "state": "NE", "lat": 41.14083, "lng": -96.23974, "route_mile": 484.0,
     "offset_miles": 2.06, "price_per_gallon": "2.92066666", "gallons": "48.400", "cost": "141.36"}
  ],
  "summary": {
    "total_fuel_cost": "473.67",
    "total_gallons_purchased": "151.592",
    "total_gallons_consumed": "201.592",
    "starting_fuel_gallons": "50.000",
    "stops": 4,
    "assumptions": {"max_range_miles": 500, "mpg": 10, "starting_fuel": "full_tank", "corridor_miles": 5.0,
                    "station_location_precision": "city_centroid", "detours_to_stations_modelled": false,
                    "station_countries": ["US"], "stop_cost_for_planning": "20.00"}
  },
  "map": {"url": "http://127.0.0.1:8000/api/v1/route-plan/map/?start=Chicago%2C+IL&finish=Los+Angeles%2C+CA",
          "geojson": {"type": "FeatureCollection", "features": ["route line, start, finish and one point per stop"]}},
  "meta": {"routing_provider": "osrm", "routing_profile": "driving", "avoid": [], "external_calls": 1,
           "cache": "miss", "computed_in_ms": 1005}
}
```

Errors share one envelope, `{"error": {"code", "message", "details"}}`:

- 400: malformed input;
- 401: API key;
- 422: a well-formed request that cannot be met, such as `location_outside_usa`,
  `same_location`, `route_not_found` or `no_feasible_fuel_plan`;
- 429: rate limit;
- 502, 503 and 504: upstream failures.

The full table is in [`docs/design/design.md`](docs/design/design.md#7-failure-modes).

## Design highlights

- **One routing call per request.** Stations are located offline (from the Census and GeoNames
  place table) and matched to the route in memory. They are never routed or geocoded per
  station. Plans are cached for 24 h by provider, rounded ends and dataset, so a repeat or the
  map page makes no call at all.
- **Exact optimizer.** A dynamic programme finds the provably cheapest plan. Prices are exact
  integers and positions are integer hundredths of a mile, so 500.00 miles needs no stop and
  500.01 needs one. It is property-tested against a brute-force oracle. It takes ≤ 2.4 ms on real
  routes, and a whole uncached request takes ~55 ms locally plus the routing call.
- **Per-stop cost ($20).** Plans minimise fuel bill + $20 × stops, then the fewest stops.
  Minimising the fuel bill alone splits fuel into many stops, some saving cents: 11 stops for
  NYC → LA, one of them 0.05 gal. $20 is about 15 minutes of truck and driver cost, so a stop
  is made only when it saves more than that; NYC → LA then takes 5 stops for $16 more fuel. The
  $20 is never added to `total_fuel_cost`; the response names it in
  `summary.assumptions.stop_cost_for_planning`.
- **Clean layering.** A pure domain, an application layer with ports, and infrastructure
  adapters. Django and DRF stay at the edges, and import-linter enforces the layering in
  `make lint`.
- **Protects free quotas.** Service-wide call budgets stay below the provider limits. A single
  12-second deadline covers every external call. Upstream answers are bounded, redirects are
  not followed, and the ORS key is never logged.
- **Production basics.** Settings are validated at startup. The service has optional API keys,
  per-client throttles, Redis for more than one worker, gunicorn, a strict CSP on the map page,
  one structured log line per request, and `X-Request-ID`.

## Assumptions

- The truck leaves with a full tank (500 mi). Cost is the fuel bought on the way, at the
  listed retail price.
- Only US stations count; the 620 Canadian rows are dropped. Duplicate OPIS ids keep their
  lowest price.
- A station sits at its city's town centre (typically 1–3 mi from its exit). Stations within 5
  miles of the route count, and the detour to them is reported but not charged.
- "In the USA" means the 50 states and DC. The Great Lakes, bays and coastal water are outside;
  inland lakes are inside.
- Ends less than 0.1 mi apart are the same place.

## Tests and lint

```sh
make test-all   # ruff, import contracts, mypy, 1,158 tests (99.9% branch coverage), perf budgets
make lint       # ruff lint + format check + import contracts
make test       # tests with coverage only
make smoke      # optional live check of ORS, OSRM and the geocoder (uses ORS quota)
```

Every automated test is offline: routes are recorded provider answers.

## Configuration and production

Settings come from environment variables, optionally loaded from `.env`; real environment
variables take precedence. Every Django setting is described in `.env.example`.
`DJANGO_ENV_FILE` names a different file (empty: none). gunicorn reads `GUNICORN_BIND` and
`GUNICORN_WORKERS` (default 1) from the process environment, not from `.env`. With `DEBUG=False`
(the default) `SECRET_KEY` and `ALLOWED_HOSTS` are required.

```sh
make run-prod   # collectstatic + gunicorn (1 worker x 8 threads) on GUNICORN_BIND, default 127.0.0.1:8000
```

On a production host install only the runtime lock:
`pip install --no-deps --requirement requirements.lock`. Run more than one worker only with
`REDIS_URL` set, so caches, throttles and budgets are shared.

## Documentation and Postman

- [`docs/design/design.md`](docs/design/design.md): high- and low-level design, request flow,
  failure modes.
- `postman/collections/Fuel Route Planner/`: a Postman v3 collection with assertions on every
  request. Open it in Postman by connecting this repository as a local Git workspace, or run it
  with the Postman CLI:
  `postman collection run "postman/collections/Fuel Route Planner" -i "2 Happy paths"`.
  Folders 1–4 run against the default `make run` server. Folder 5 needs its own server
  settings, given in the folder's description.

## Reference data and attribution

`data/` holds the provided price list and files built from public sources by
`make build-places`. Those are `us_places.csv`, the offline place table, and
`us_boundary.geojson`, the 50 states and DC. Two hand-curated override files sit beside them.
`make load-data` loads all of these; running servers pick up new data on restart.

- Place names and town centres: [GeoNames](https://www.geonames.org/), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Places and state boundaries: US Census Bureau Gazetteer and cartographic boundary files
  (public domain).
- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
- Routing by [OSRM](https://project-osrm.org/) and [openrouteservice](https://openrouteservice.org/)
  (HeiGIT); geocoding by openrouteservice.
