# Remote HTTP image for the Groww MCP server (Azure Container Apps).
# Builds the upstream `growmcp` package and runs it over Streamable HTTP
# behind a bearer-token guard (see deploy/http_server.py).

FROM python:3.11-alpine AS builder

WORKDIR /app

# Build dependencies for native wheels (cryptography, etc.)
RUN apk add --no-cache gcc musl-dev libffi-dev

# Copy project files (build context must be the repo root)
COPY pyproject.toml .
COPY src/ src/
COPY CLAUDE.md .

# Install the package plus the ASGI server used by the HTTP entrypoint.
# Pin `mcp` to a known-good version: newer releases moved/removed
# `mcp.server.fastmcp`, which the upstream `growmcp` package imports. Leaving it
# unpinned makes rebuilds non-reproducible and can break startup with
# "ModuleNotFoundError: No module named 'mcp.server.fastmcp'".
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir . "uvicorn>=0.30" "mcp==1.28.1" "apscheduler>=3.10,<4" "tzdata" && \
    python -c "import mcp.server.fastmcp; print('mcp.server.fastmcp OK')" && \
    find /usr/local/lib/python3.11/site-packages -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true


# ---------- Production stage ----------
FROM python:3.11-alpine

WORKDIR /app

# Non-root user
RUN addgroup -g 1000 appgroup && \
    adduser -u 1000 -G appgroup -s /bin/sh -D appuser

# Copy installed packages and console scripts
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /app/src /app/src

# HTTP entrypoint + in-process routine scheduler (background worker)
COPY deploy/http_server.py /app/http_server.py
COPY deploy/routine_scheduler.py /app/routine_scheduler.py

# Admin console (SQLite store + routes + static assets)
COPY deploy/admin/ /app/admin/

RUN chown -R appuser:appgroup /app

USER appuser

# Defaults (override in Azure Container Apps)
ENV MCP_TRANSPORT=streamable-http \
    PORT=8080 \
    PYTHONUNBUFFERED=1

EXPOSE 8080

# NOTE: Do NOT bake credentials into the image. Provide at runtime:
#   GROWW_TOTP_TOKEN, GROWW_TOTP_SECRET, MCP_BEARER_TOKEN
CMD ["python", "/app/http_server.py"]
