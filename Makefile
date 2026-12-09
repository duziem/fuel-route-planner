PYTHON ?= python3.14
VENV := .venv
BIN := $(VENV)/bin

.DEFAULT_GOAL := help
.PHONY: help setup lock run run-prod test perf test-all lint format typecheck clean

help: ## List the available targets
	@echo "Usage: make <target>"
	@echo
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-10s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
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

run: ## [safe] Start the development server with DEBUG on
	DEBUG=True $(BIN)/python manage.py runserver

run-prod: ## Collect static files and serve with gunicorn (needs SECRET_KEY and ALLOWED_HOSTS)
	$(BIN)/python manage.py collectstatic --noinput
	$(BIN)/gunicorn --config gunicorn.conf.py

test: ## [safe] Run the test suite with branch coverage (fails under 95%)
	$(BIN)/pytest --cov

perf: ## [safe] Run the latency budget tests without coverage
	$(BIN)/pytest -m perf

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
