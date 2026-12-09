# Fuel Route Planner API

A Django API that takes a start and finish location in the USA and returns the driving route,
the cost-optimal fuel stops for a 500-mile-range, 10-mpg vehicle, and the total fuel cost.

## Quick start

Requires Python 3.14 and `make`.

```sh
make setup              # create .venv and install the locked dependencies
cp .env.example .env    # local settings; routes with the public OSRM demo server, no key needed
make load-data          # create the SQLite tables and load stations and places (~1 s)
make run                # development server on http://127.0.0.1:8000 (DEBUG on)
make test-all           # lint, import-layer contracts, type check, tests with coverage
```

`make help` lists every target. Without a `.env`, routing defaults to openrouteservice
(`ROUTING_PROVIDER=ors`) and the server refuses to start until `ORS_API_KEY` is set.

### Configuration

Settings come from environment variables, optionally loaded from a `.env` file in the project
root (see `.env.example`; real environment variables take precedence). `DJANGO_ENV_FILE` points
at a different file, or disables file loading when set to an empty value. With `DEBUG=False` (the
default) `SECRET_KEY` and `ALLOWED_HOSTS` must be set. Health probes must send a `Host` header
listed in `ALLOWED_HOSTS` (or the probe's target IP must be listed), otherwise they get a 400.

### Production-style run

```sh
cp .env.example .env   # then set SECRET_KEY, ALLOWED_HOSTS and the routing settings
make run-prod          # collectstatic + gunicorn (gthread, 1 worker x 8 threads)
```

On a production host install only the runtime lock:
`pip install --no-deps --requirement requirements.lock`.

gunicorn reads `GUNICORN_BIND` (default `127.0.0.1:8000`) and `GUNICORN_WORKERS` (default 1)
from the process environment, not from `.env`. Run more than one worker only with `REDIS_URL`
set: otherwise every worker keeps its own cache, throttles and upstream budget, so the limits
multiply by the worker count (gunicorn logs a warning at startup).

## Endpoints

| Path | Purpose |
|---|---|
| `GET /healthz` | Readiness probe (no auth): 200 with the station count and dataset checksum once data is loaded, 503 before. |

## Reference data

`data/` holds the provided price list and the files built from public sources by
`make build-places` (`scripts/build_places.py`): `us_places.csv` (US places for offline
geocoding), `us_boundary.geojson` (the 50 states and DC) and the hand-curated
`place_overrides.csv` and `station_overrides.csv`. `make load-data` loads them; running servers pick up new data on restart.

## Attribution

- Place names and town centres: [GeoNames](https://www.geonames.org/), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Places and state boundaries: US Census Bureau Gazetteer and cartographic boundary files
  (public domain).
- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
- Routing and geocoding by [openrouteservice](https://openrouteservice.org/) (HeiGIT).
