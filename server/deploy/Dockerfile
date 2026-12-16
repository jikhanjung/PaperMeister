# syntax=docker/dockerfile:1
# PaperMeister Server image. The build context is the repository root, because the
# image carries the shared papermeister/ core next to the server:
#
#     docker build -f server/deploy/Dockerfile --target test .   # the server tests
#     docker build -f server/deploy/Dockerfile .                 # the image
#
# server/deploy/build.sh does both, then the image smoke (and push with --push).
# What goes into the context is allow-listed in Dockerfile.dockerignore.

FROM python:3.12-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY server/requirements.lock /tmp/requirements.lock
# A TLS-intercepting institutional proxy re-signs PyPI with a root CA that pip's
# certifi bundle lacks (devlog 093). build.sh passes the build host's CA bundle as an
# optional secret; without it pip uses its own bundle.
RUN --mount=type=secret,id=cabundle \
    python -m venv /opt/venv \
 && if [ -s /run/secrets/cabundle ]; then export PIP_CERT=/run/secrets/cabundle; fi \
 && /opt/venv/bin/pip install --require-hashes -r /tmp/requirements.lock

# ── test: the server tests as a build step, so the build host needs only docker.
# Same base and locks as the image, plus pytest. Not part of the final image.
FROM python:3.12-slim AS test
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app:/app/backend
COPY server/requirements-dev.lock /tmp/requirements-dev.lock
# git: the wiki tests make a repository (wiki.store), as the image does.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN --mount=type=secret,id=cabundle \
    if [ -s /run/secrets/cabundle ]; then export PIP_CERT=/run/secrets/cabundle; fi \
 && pip install --require-hashes -r /tmp/requirements-dev.lock
COPY papermeister/ /app/papermeister/
COPY server/backend/ /app/backend/
# The sync client: its end-to-end tests run here; the image carries it for the download page.
COPY server/syncclient/ /app/syncclient/
WORKDIR /app/backend
RUN python -m pytest -q -p no:cacheprovider \
 && DJANGO_SETTINGS_MODULE=pmserver.settings_test python manage.py makemigrations --check --dry-run

# ── clis: the model CLIs the assistant role runs (stage 2 web chat). Both npm packages
# ship a native binary — Claude Code glibc, Codex static musl — so the image takes the
# binaries and needs no Node. Pinned: bump here, and rerun askpapers before shipping.
FROM node:22-slim AS clis
ARG CLAUDE_CODE_VERSION=2.1.340
ARG CODEX_VERSION=0.175.0
RUN --mount=type=secret,id=cabundle \
    if [ -s /run/secrets/cabundle ]; then \
        export NODE_EXTRA_CA_CERTS=/run/secrets/cabundle npm_config_cafile=/run/secrets/cabundle; fi \
 && npm install -g --no-fund --no-audit \
        @anthropic-ai/claude-code@$CLAUDE_CODE_VERSION @openai/codex@$CODEX_VERSION \
 && mkdir -p /out \
 && cp /usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe /out/claude \
 && cp -a /usr/local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl /out/codex

# ── the image
FROM python:3.12-slim
ARG VERSION=0.0.0
ARG REVISION=unknown
LABEL org.opencontainers.image.title="PaperMeister Server" \
      org.opencontainers.image.source="https://github.com/jikhanjung/PaperMeister" \
      org.opencontainers.image.licenses="GPL-3.0-or-later" \
      org.opencontainers.image.version="$VERSION" \
      org.opencontainers.image.revision="$REVISION"

# git: the library wiki is a git repository (wiki.store).
# gosu: the entrypoint starts as root (to fix mount ownership) and drops to the
# owner of the DB mount before running anything else.
# postgresql-client: pg_dump and pg_restore for the backups, of the server's own major
# version (docker-compose.yml) — an older pg_dump refuses a newer server. From PostgreSQL's
# own repository, by the key its image carries; over http, since apt checks signatures.
COPY --from=postgres:18 /usr/local/share/keyrings/postgres.gpg.asc /usr/share/keyrings/postgres.gpg.asc
RUN . /etc/os-release \
 && echo "deb [signed-by=/usr/share/keyrings/postgres.gpg.asc] http://apt.postgresql.org/pub/repos/apt $VERSION_CODENAME-pgdg main" \
      > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates gosu git postgresql-client-18 \
 && rm -rf /var/lib/apt/lists/* \
 && gosu nobody true \
 && useradd --uid 1000 --user-group --no-create-home --home-dir /tmp app

COPY --from=deps /opt/venv /opt/venv
COPY --from=clis /out/claude /usr/local/bin/claude
COPY --from=clis /out/codex /opt/codex
RUN ln -s /opt/codex/bin/codex /usr/local/bin/codex
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app:/app/backend \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_PATH=/app/hostdb/pmserver.sqlite3 \
    PMSERVER_DATA_DIR=/app/data \
    PAPERMEISTER_DATA_DIR=/app/data/core

COPY papermeister/ /app/papermeister/
COPY server/backend/ /app/backend/
# The sync client, zipped on request by the web's download page (library/downloads.py).
COPY server/syncclient/pmsync/ /app/syncclient/pmsync/
COPY server/deploy/entrypoint.sh /app/entrypoint.sh
WORKDIR /app/backend
# Static files are part of the image, served by WhiteNoise.
RUN chmod 0755 /app/entrypoint.sh \
 && DJANGO_SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput -v0

EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["web"]
