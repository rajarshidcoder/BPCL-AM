# stage 1: builder
FROM python:3.12-slim AS builder

WORKDIR /build

# Create virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy requirements first (cache-friendly)
COPY requirements.txt requirements-dev.txt ./

# Install production dependencies
RUN pip install --no-cache-dir -U pip setuptools wheel && \
    pip install --no-cache-dir -r requirements.txt

# Optional: install dev dependencies
ARG INSTALL_DEV=false
RUN if [ "$INSTALL_DEV" = "true" ]; then \
    pip install --no-cache-dir -r requirements-dev.txt; \
    fi

# Cleanup to reduce size: Remove python cache files and unneeded binaries
RUN find /opt/venv -type d -name "__pycache__" -exec rm -rf {} + || true && \
    find /opt/venv -type f -name "*.pyc" -delete || true && \
    # Remove tests, doc, examples from site-packages
    find /opt/venv -type d -name "tests" -exec rm -rf {} + || true && \
    find /opt/venv -type d -name "test" -exec rm -rf {} + || true && \
    find /opt/venv -type d -name "examples" -exec rm -rf {} + || true

# stage 2: final runtime image
FROM python:3.12-slim

# Create non-root user + group early (best practice: before heavy COPY/INSTALL)
RUN groupadd -r appgroup && \
    useradd -r -g appgroup -u 1000 -m -s /bin/bash appuser

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PADDLE_MODELS_DIR=/app/paddle_models
ENV PATH="/opt/venv/bin:$PATH"

# Install system packages required for PaddleOCR + other tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    dos2unix \
    postgresql-client \
    libmagic1 \
    libgomp1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender-dev \
    libgl1 && \
    apt-get autoremove -y && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy virtual env from builder
COPY --from=builder /opt/venv /opt/venv

# Copy application code securely
COPY --chown=appuser:appgroup . .

# Run dos2unix on entrypoint script
RUN dos2unix docker-entrypoint.sh && \
    chmod +x docker-entrypoint.sh

# Important: switch to non-root user **before** runtime
USER appuser

# Expose port
EXPOSE 8000

# entrypoint will run alembic upgrade head then start uvicorn
CMD ["/bin/sh", "-c", "dos2unix -q docker-entrypoint.sh && sh docker-entrypoint.sh"]