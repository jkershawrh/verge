# Containerfile — VERGE Platform (gateway + all components)
FROM python:3.12-slim

WORKDIR /app

# Install uv for fast, locked dependency management
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Copy project files
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY contracts ./contracts
COPY tests ./tests
COPY rubric ./rubric

# Install dependencies (production only)
RUN uv sync --frozen --no-dev --no-install-project && \
    uv pip install --python .venv/bin/python .

# Non-root user + data directory (create BEFORE switching user)
RUN useradd --create-home --uid 1000 verge && \
    mkdir -p /data && \
    chown -R verge:verge /app /data
USER verge

# Persistent data directory
ENV VERGE_ROOT=/data
VOLUME ["/data"]

# VERGE_MCP_TOKEN is REQUIRED (fail-closed)
# Bind a Secret to it in the deployment
EXPOSE 8790 8791

# Health check
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD curl -sf http://localhost:8791/health || exit 1

CMD [".venv/bin/python", "-m", "verge.gateway"]
