# Containerfile — VERGE Platform (gateway + all components)
FROM python:3.12-slim

WORKDIR /app

# Install uv for fast, locked dependency management — PINNED to the
# version that resolved the lock on this repo (the 2026-12-09 audit
# flagged the moving :latest builder tag as a reproducibility risk).
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv

# Copy project files (runtime only: no tests/rubric in the production
# image — contracts/ IS runtime state, verge.contracts reads its
# schemas from disk at validation time).
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY contracts ./contracts

# Install dependencies (production only)
RUN uv sync --frozen --no-dev --no-install-project && \
    uv pip install --python .venv/bin/python .

# Non-root user + data directory (create BEFORE switching user)
RUN useradd --create-home --uid 1000 verge && \
    mkdir -p /data/registry && \
    chown -R verge:verge /app /data
USER verge

# Persistent data directory. The registry root lives UNDER the volume:
# the gateway writes the token store, access log, domains and events at
# VERGE_ROOT's PARENT, so a bare /data default made it try to create
# /tokens and /access.log at the filesystem root — PermissionError at
# the first authenticated request (audit F15; DEPLOYMENT.md documented
# the workaround — the default is now simply correct).
ENV VERGE_ROOT=/data/registry
VOLUME ["/data"]

# VERGE_MCP_TOKEN is REQUIRED (fail-closed)
# Bind a Secret to it in the deployment
EXPOSE 8790 8791

# Health check — python:3.12-slim ships NO curl, and nothing installs
# it, so the old curl-based check could never succeed on any host that
# honors Docker HEALTHCHECKs (audit finding); stdlib urllib instead.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD [".venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8791/health', timeout=3)"]

CMD [".venv/bin/python", "-m", "verge.gateway"]
