# CI's gates (.github/workflows/ci.yml), to run before a push. `make check` runs them all; CI also runs
# pytest on the lowest dependency versions pyproject.toml allows. `make check-linux` runs the same checks
# in a Linux container, and needs Docker. `make check-install-linux` runs install.sh and its first run on a
# fresh Linux box in a container: it needs Docker, the network and a Claude token (README.md).
.PHONY: setup lint typecheck test build e2e check check-linux check-install-linux check-install-mac format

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

# no host folder is mounted, so nothing reaches this machine's HOME; IPv6 loopback on for the ::1 tests,
# as CI has it; no network, which no check needs; and --init, for a pid 1 that reaps the processes the
# tests orphan, which the image's runuser does not, as a test waits for one to be gone
check-linux:
	docker build -f tests/linux/Dockerfile -t ai-fact-linux-test .
	docker run --rm --init --network none --sysctl net.ipv6.conf.all.disable_ipv6=0 ai-fact-linux-test

# a stock ubuntu:24.04, from the missing curl to the page open in a real Firefox there, then the whole first run in
# it with a real Claude, signed in by a Claude token (tests/linux/fresh-install.sh; README.md)
check-install-linux:
	bash tests/linux/fresh-install.sh

# install.sh on this Mac as a new user runs it, then the whole first run in Chrome with a real Claude, signed in by a
# Claude token or by the person once
check-install-mac:
	bash tests/mac/fresh-install.sh

format:
	uv run ruff format
	uv run ruff check --fix
