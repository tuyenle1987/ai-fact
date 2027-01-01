# CI's gates (.github/workflows/ci.yml), to run before a push. `make check` runs them all; CI also runs
# pytest on the lowest dependency versions pyproject.toml allows.
.PHONY: setup lint typecheck test build e2e check format

setup:
	uv sync --locked
	cd web && npm ci

lint:
	uv run ruff check
	uv run ruff format --check
	cd web && npm run lint

typecheck:
	uv run mypy src
	cd web && npm run typecheck

test:
	uv run pytest --cov=ai_fact
	cd web && npm test

build:
	cd web && npm run build

# the e2e serves the built page; locally it drives the installed Google Chrome
e2e: build
	cd web && npm run e2e

check: lint typecheck test e2e

format:
	uv run ruff format
	uv run ruff check --fix
