FROM python:3.11-alpine AS builder

WORKDIR /app

# Install build dependencies
RUN apk add --no-cache gcc musl-dev libffi-dev

# Copy project files
COPY pyproject.toml .
COPY src/ src/
COPY CLAUDE.md .

# Install the package with minimal dependencies
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir . && \
    find /usr/local/lib/python3.11/site-packages -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true && \
    find /usr/local/lib/python3.11/site-packages -type d -name "tests" -exec rm -rf {} + 2>/dev/null || true && \
    find /usr/local/lib/python3.11/site-packages -type d -name "test" -exec rm -rf {} + 2>/dev/null || true && \
    find /usr/local/lib/python3.11/site-packages -name "*.pyc" -delete 2>/dev/null || true && \
    find /usr/local/lib/python3.11/site-packages -name "*.pyo" -delete 2>/dev/null || true

# Production stage
FROM python:3.11-alpine

WORKDIR /app

# Create non-root user
RUN addgroup -g 1000 appgroup && \
    adduser -u 1000 -G appgroup -s /bin/sh -D appuser

# Copy only necessary files from builder
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin/growmcp /usr/local/bin/growmcp
COPY --from=builder /app/src /app/src

# Set ownership
RUN chown -R appuser:appgroup /app

USER appuser

# Note: Pass credentials at runtime via -e flags, not baked into image
# docker run -e GROWW_API_KEY=xxx -e GROWW_API_SECRET=xxx growmcp

ENTRYPOINT ["growmcp"]
