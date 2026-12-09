PYTHON ?= python3.14
VENV := .venv
BIN := $(VENV)/bin

# Public sources of the committed place list and US outline (see scripts/build_places.py).
GAZETTEER_URL := https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/2025_Gaz_place_national.zip
GEONAMES_URL := https://download.geonames.org/export/dump/US.zip
STATES_URL := https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_500k.zip

.DEFAULT_GOAL := help
.PHONY: help setup lock load-data build-places run run-prod test perf smoke test-all lint format typecheck clean

help: ## List the available targets
	@echo "Usage: make <target>"
	@echo
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-13s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo
	@echo "Targets marked [safe] only set up the local environment, start the dev server"
	@echo "or run tests and lint. The others modify files or serve production traffic."

setup: ## [safe] Create .venv and install the locked dev dependencies
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --no-deps --requirement requirements-dev.lock
	$(BIN)/pip check

lock: ## Re-resolve requirements*.txt and rewrite the lock files
	rm -rf $(VENV)-lock
	$(PYTHON) -m venv $(VENV)-lock
	$(VENV)-lock/bin/pip install --requirement requirements.txt
	$(VENV)-lock/bin/pip freeze --all --exclude pip > $(VENV)-lock/runtime.lock
	$(VENV)-lock/bin/pip install --requirement requirements-dev.txt \
		--constraint $(VENV)-lock/runtime.lock
	$(VENV)-lock/bin/pip freeze --all --exclude pip > $(VENV)-lock/dev.lock
	mv $(VENV)-lock/runtime.lock requirements.lock
	mv $(VENV)-lock/dev.lock requirements-dev.lock
	rm -rf $(VENV)-lock

load-data: ## [safe] Apply migrations and load the reference data; fails on any bad or unlocated row
	DEBUG=True $(BIN)/python manage.py migrate --noinput
	DEBUG=True $(BIN)/python manage.py load_reference_data --strict

build-places: ## Download the public sources and regenerate data/us_places.csv and us_boundary.geojson
	@raw=$$(mktemp -d) && trap 'rm -rf "$$raw"' EXIT && \
	mkdir "$$raw/gazetteer" "$$raw/geonames" "$$raw/states" && \
	curl -fsSL -o "$$raw/gazetteer/places.zip" $(GAZETTEER_URL) && \
	curl -fsSL -o "$$raw/geonames/US.zip" $(GEONAMES_URL) && \
	curl -fsSL -o "$$raw/states/states.zip" $(STATES_URL) && \
	$(BIN)/python -I scripts/build_places.py \
		--gazetteer-zip "$$raw/gazetteer/places.zip" \
		--geonames-zip "$$raw/geonames/US.zip" \
		--states-zip "$$raw/states/states.zip" \
		--fuel-prices data/fuel-prices-for-be-assessment.csv \
		--out-dir data

run: ## [safe] Start the development server with DEBUG on
	DEBUG=True $(BIN)/python manage.py runserver

run-prod: ## Collect static files and serve with gunicorn (needs SECRET_KEY and ALLOWED_HOSTS)
	$(BIN)/python manage.py collectstatic --noinput
	$(BIN)/gunicorn --config gunicorn.conf.py

test: ## [safe] Run the test suite with branch coverage (fails under 95%)
	$(BIN)/pytest --cov

perf: ## [safe] Run the latency budget tests without coverage
	$(BIN)/pytest -m perf

smoke: ## Live check of ORS, OSRM and the geocoder with a cross-country route (uses ORS quota)
	DEBUG=True $(BIN)/python manage.py check_upstreams

test-all: lint typecheck test perf ## [safe] Lint, import contracts, type check, tests with coverage, perf

lint: ## [safe] Ruff lint and format check, then the import-layer contracts
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .
	$(BIN)/lint-imports

format: ## Apply ruff formatting and safe lint fixes
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

typecheck: ## [safe] Run mypy with the Django and DRF plugins
	$(BIN)/mypy

clean: ## Remove caches, coverage output and collected static files
	rm -rf $(VENV)-lock .import_linter_cache .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage htmlcov staticfiles
	find . -path ./$(VENV) -prune -o -name __pycache__ -type d -exec rm -rf {} +
