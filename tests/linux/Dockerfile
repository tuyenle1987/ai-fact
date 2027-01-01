# `make check` on Linux; `make check-linux` builds and runs this.
FROM node:24-slim AS node
FROM ghcr.io/astral-sh/uv:0.12.13 AS uv

FROM ubuntu:24.04
# Ubuntu's own Python 3.12 (CI's is uv's), and git from the git-core PPA, the 2.56 CI has: Ubuntu's git 2.43
# runs no hook named in config and reads no multi-pack-index chain, which the git connector's tests plant.
# perl for the system shasum that install.sh's test runs.
RUN apt-get update && apt-get install -y --no-install-recommends software-properties-common \
  && add-apt-repository -y ppa:git-core/ppa \
  && apt-get install -y --no-install-recommends python3 git make perl \
  && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
  && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
# CI's UV_VERSION, the uv that wrote uv.lock
COPY --from=uv /uv /uvx /usr/local/bin/
# CI=true as on CI: Playwright's chromium, forbidOnly and CI's reporter. The browsers go where the
# test user reads them, and uv must take Ubuntu's Python rather than download one.
ENV CI=true PLAYWRIGHT_BROWSERS_PATH=/ms-playwright UV_PYTHON_DOWNLOADS=never
# not root, as CI's runner is not: root reads and writes past file modes. The image has ubuntu (uid 1000).
RUN install -d -o ubuntu -g ubuntu /app
WORKDIR /app
USER ubuntu
# the dependencies first, keyed on the lockfiles, so a code change does not reinstall them
COPY --chown=ubuntu:ubuntu web/package.json web/package-lock.json web/
RUN cd web && npm ci
# root: --with-deps installs chromium's system packages with apt, which CI runs with sudo
USER root
RUN cd web && npx playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*
USER ubuntu
COPY --chown=ubuntu:ubuntu pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-install-project
COPY --chown=ubuntu:ubuntu . .
RUN uv sync --locked
# uv run takes the .venv as synced here: it sees the image's src folder as changed since this build and
# would rebuild the project on every run, fetching its build backend when the cache lacks it
ENV UV_NO_SYNC=1
# started as root, so the test user cannot signal pid 1, as on CI: the test of a runner this user
# cannot signal points at pid 1. The checks still run as ubuntu.
USER root
CMD ["runuser", "-u", "ubuntu", "--", "make", "check"]
