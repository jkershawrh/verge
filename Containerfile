# Containerfile — VERGE MCP server (pre-pilot artifact)

FROM python:3.12-slim

WORKDIR /app

# uv for fast, locked installs
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock ./
COPY src ./src
COPY contracts ./contracts

RUN uv sync --frozen --no-dev --no-install-project && \
    uv pip install --python .venv/bin/python .

# Non-root
RUN useradd --create-home verge && chown -R verge:verge /app
USER verge

ENV VERGE_ROOT=/data
VOLUME ["/data"]

# VERGE_MCP_TOKEN is REQUIRED (the server fails closed without it).
# Bind a Secret to it in the deployment manifest.
EXPOSE 8790

CMD [".venv/bin/python", "-m", "verge.mcp_server"]
