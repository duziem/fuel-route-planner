# Design

High- and low-level design of the fuel route planner.

## 1. What the service does

`GET /api/v1/route-plan/?start=…&finish=…` takes two US locations and returns:

- the driving route (distance, duration, GeoJSON line, and a link to an HTML map);
- the cost-optimal fuel stops for a truck with a 500-mile range at 10 mpg that leaves with a
  full tank;
- the money spent on fuel (`summary.total_fuel_cost`).

Prices come from the supplied OPIS list. Stations have no coordinates there, so they are placed
at their city's town centre from an offline place table. One routing call is made per uncached
request, none for a cached one.

## 2. Components and layering

```
planner/
  domain/          pure Python + numpy: geometry, corridor matching, optimizer, money, errors
  application/     use case (PlanRoute), location resolver, ports (protocols), deadline, errors
  infrastructure/  Django models, CSV loaders, station index, routing (ORS, OSRM), geocoder
                   (Pelias), plan/geocode caches, upstream budgets, HTTP client
  composition.py   the one place adapters are wired into the use case
  api/             DRF views, serializers (validation + schema), presenters, auth, throttles,
                   error mapping, map template
fuel_planner/      Django settings (all configuration validated at startup), URLs, WSGI
```

Dependencies point inwards only. `make lint` enforces this with import-linter contracts:

| Layer | May import | May not import |
|---|---|---|
| `domain` | stdlib, numpy | Django, DRF, requests, any other layer |
| `application` | `domain` | Django, `infrastructure`, `api` |
| `infrastructure` | `domain`, `application` (ports), Django, requests | `api`, `composition` |
| `api` | `application`, `domain`, `composition`, Django, DRF | `infrastructure` |

Ports (`planner/application/ports.py`): `RoutingProvider`, `Geocoder`, `PlaceLookup`,
`PlanCache`, `GeocodeCache`, `UpstreamBudget`, `StationIndexSource`. Tests replace each with a
fake; production wiring lives in `composition.py`.

## 3. Request flow

```mermaid
sequenceDiagram
    participant C as Client
    participant V as RoutePlanView
    participant U as PlanRoute
    participant R as LocationResolver
    participant K as Plan cache
    participant B as Directions budget
    participant P as Routing provider (OSRM / ORS)
    C->>V: GET /api/v1/route-plan/?start&finish
    V->>V: API key, throttle, validate query (400)
    V->>U: execute(start, finish)
    U->>U: station index ready? (503 service_not_ready)
    U->>R: resolve start, then finish
    R-->>U: lat,lng | place table | geocoder (cached, budgeted)
    U->>U: same place? (422 same_location)
    U->>K: get(plan key)
    alt hit (plan or cached failure)
        K-->>U: plan (0 external calls)
    else miss
        U->>B: acquire (503 upstream_unavailable)
        U->>P: route(start, finish, deadline)
        P-->>U: geometry, duration
        U->>U: corridor match -> optimizer -> money -> simplified line
        U->>K: store plan (24 h) or key-determined failure (1 h)
    end
    U-->>V: PlanResult
    V-->>C: 200 JSON (Cache-Control: private, no-store, X-Request-ID)
```

The map page (`/api/v1/route-plan/map/`) runs the same use case and renders HTML. Opened
from `map.url` it is a plan cache hit.

One 12-second deadline covers every external call of a request (up to two geocodes and one
route). An uncached request therefore makes 1 routing call, plus 0–2 geocodes for free text.

## 4. Data model

SQLite, loaded once by `make load-data` (`load_reference_data --strict`):

| Table | Rows | Purpose |
|---|---|---|
| `Station` | 6,626 | OPIS id (primary key), name, address, city, state, lat/lng (town centre), lowest price (Decimal, 8 places), geocode source |
| `Place` | ~34,000 | `(name_key, state)` unique; display name, lat/lng, rank (population), source. Offline geocoding of station cities and typed `City, ST` |

The loader drops Canadian rows (620) and merges duplicate OPIS ids, keeping the lowest price
(905 rows merged). A row whose city cannot be placed fails the strict load. Hand-checked
overrides live in `data/place_overrides.csv` and `data/station_overrides.csv`. The US outline
(`data/us_boundary.geojson`, the 50 states and DC) is read at startup.

At startup (`wsgi.py`) each process builds an in-memory `StationIndex` (stations bucketed in a
0.1° grid) and a dataset checksum. If no data is loaded yet, the server still starts, answers
503, and builds the index on the first request after `make load-data`. The checksum is part of every plan cache key and is shown by `/healthz`.
Reloaded data is picked up on restart.

Domain values are frozen dataclasses: `Coordinate`, `Route` (read-only numpy arrays of points
and cumulative miles), `Station`, `Candidate` (station + integer route position in hundredths
of a mile + offset), `Purchase`, `FuelStop`, `FuelPlan`.

## 5. Low-level design of the core

### 5.1 Location resolution

Tried in order:

1. `lat,lng` (ASCII decimal). Range errors and swapped pairs are a 400 with a hint.
2. `City, ST` or `City, State Name`, from the place table. A trailing `USA` and a ZIP are
   ignored. Canadian provinces, Mexican states and US territories are a 422 with no lookup.
3. A place-table miss (searched within the typed state) or any other text goes to the Pelias
   geocoder on openrouteservice, if `ORS_API_KEY` is set.
   Results are cached for 30 days and misses for 1 hour, and calls are budgeted.

Every resolved point must be inside the US outline; the Great Lakes, bays and coastal water
count as outside, inland lakes as inside.

### 5.2 Corridor matching

- The route is resampled every 0.5 mi.
- Stations in grid cells near the samples are measured with a local equirectangular
  projection.
- A station within `CORRIDOR_MILES` (default 5) of a sample becomes a candidate. Its position
  is its nearest sample in the first pass, and stations at the same position keep only the
  cheapest.
- About 33 ms on a 2,800-mile route.

### 5.3 Optimizer

The model is one-dimensional and uses integer hundredths of a mile; the tank is 50,000 = 500 mi.
The objective is

    minimise  fuel bill + $20 × number of stops,   then the fewest stops

- The $20 per stop (`STOP_COST`) only chooses the plan. Without it, the cost-optimal plan
  splits fuel across many stops, some for cents. With it, a stop is added only when it saves
  more than $20 of fuel. `total_fuel_cost` is the fuel bought, and the response names the stop
  cost in `summary.assumptions.stop_cost_for_planning`.
- Some optimal plan only ever fills the tank or buys just enough to arrive empty at its next
  stop. That gives an exact dynamic programme over two arrival states per station, O(n·k) with
  suffix minima: ≤ 2.4 ms on real routes, ~9 ms on a synthetic worst case of 414 candidates.
- Costs are exact integers. Ties are broken in a fixed order, so the input order never matters.
- A stretch longer than 500 mi with no station is a 422 `no_feasible_fuel_plan` naming the gap.
- The optimizer is property-tested against a brute-force oracle over every fuel level.

### 5.4 Money

Gallons are `hundredths / 1000`, exact to 0.001. A stop's cost is gallons × full-precision
price, rounded half up to the cent. Totals are sums of the stop lines, so a response reconciles
line by line.

## 6. Caching and budgets

Three cache aliases (local memory per process, or Redis databases *n*, *n + 1*, *n + 2*):

| Alias | Holds | Failure policy |
|---|---|---|
| `default` | plans (24 h), key-determined failures (1 h), geocodes (30 d / 1 h) | best effort: errors are misses, logged |
| `counters` | upstream budgets: directions 35/min and 1,900/day, geocoding 90/min and 900/day | **fail closed**: 503, because the shared ORS quota cannot be watched |
| `throttles` | per-client request history (`ROUTE_PLAN_THROTTLE_RATE`, default 30/min) | **fail open** with a warning |

- **Plan key.** A SHA-256 of the provider profile, both ends rounded to 4 decimals (~11 m),
  the dataset checksum and a settings fingerprint (code version, stop cost, corridor, step,
  simplification). The provider is called with the rounded ends, so a cached plan is a pure
  function of its key.
- **Stored values.** Both caches store JSON they encode themselves, never pickles.
- **Budget windows.** Budgets use 10-second buckets read over a 70-second window, so no rolling
  60 seconds can exceed the provider limit.
- **Workers.** More than one gunicorn worker needs `REDIS_URL`. Otherwise each worker keeps its
  own counters and the limits multiply.

## 7. Failure modes

| Situation | Status, code | Notes |
|---|---|---|
| Missing, empty, over-long, control characters, bad or swapped coordinates | 400 `invalid_request` | `details` names the field |
| No or wrong `X-API-Key` (keys enabled) | 401 `unauthorized` | `WWW-Authenticate: ApiKey`; the map also accepts its signed token |
| Too many requests from one client | 429 `rate_limited` | `Retry-After` |
| Place unknown / outside the 50 states + DC / free text with no geocoder | 422 `location_not_found` / `location_outside_usa` / `unsupported_location_format` | `details.end` |
| Ends under 0.1 mi apart | 422 `same_location` | no routing call |
| Provider: no route / end not on a road / too long | 422 `route_not_found` / `location_not_routable` / `route_too_long` | cached for 1 h |
| No station for more than 500 mi | 422 `no_feasible_fuel_plan` | `details` has the gap |
| Provider failed, malformed or oversized answer, moved host | 502 `upstream_error` | one retry for connection failures and 502/503/504 |
| Provider rejected the key or rate-limited us; our budget is spent; counter store down | 503 `upstream_unavailable` | `Retry-After` when known |
| Geocoder failed (including timeouts) | 503 `geocoder_unavailable` | message suggests `City, ST` or `lat,lng` |
| Routing call timed out | 504 `upstream_timeout` | 3 s connect (retried once) or 8 s read per attempt, all within the 12 s request deadline |
| Station data not loaded | 503 `service_not_ready` | also from `/healthz` |
| Anything unexpected | 500 `internal_error` | logged with the traceback |

Unknown paths answer 404 in the same JSON envelope when DEBUG is off.

The HTTP client never follows redirects, so the ORS key is never forwarded. It bounds each body
at 8 MiB and runs each exchange in a worker thread, so the deadline holds even against a server
that trickles bytes. The key is never logged or echoed.

## 8. Performance

Measured by `make perf` on a recorded New York → Los Angeles route (the first two rows on the real
station data, the optimizer on 7,000 synthetic stations, 414 candidates, a worst case):

| Path | Median |
|---|---|
| Uncached plan, excluding the routing call | ~55 ms (budget 150 ms) |
| Cache hit | ~2.4 ms (budget 20 ms) |
| Optimizer alone | ~9 ms (budget 30 ms) |

Live, the routing call dominates: uncached requests took 0.14–1.9 s with OSRM in a manual run.

## 9. Deployment

- gunicorn (`make run-prod`) runs one gthread worker with 8 threads. Static files are served
  by WhiteNoise.
- DEBUG is off by default; `SECRET_KEY` and `ALLOWED_HOSTS` are then required.
- Behind a TLS proxy, see `USE_X_FORWARDED_PROTO`, `NUM_PROXIES` and the `SECURE_*` settings in
  `.env.example`.
- `/healthz` needs no credentials and is never throttled or redirected.
