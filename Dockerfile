# Multi-stage non-root container build for Darkrai
# Stage 1: Dependency builder
FROM python:3.12-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.lock /build/requirements.lock
RUN pip install --no-cache-dir --upgrade pip && \
    pip wheel --no-cache-dir --no-deps --wheel-dir /build/wheels -r requirements.lock

# Stage 2: Runtime runner
FROM python:3.12-slim AS runner

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Run as non-root user (UID 10001)
RUN groupadd -g 10001 darkrai && \
    useradd -u 10001 -g darkrai -s /bin/bash -m darkrai

COPY --from=builder /build/wheels /wheels
COPY backend/requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.lock && \
    rm -rf /wheels

# Copy packaging metadata and application source code
COPY pyproject.toml README.md /app/
COPY backend /app/backend

# Install backend package in editable mode consistent with CI
RUN pip install --no-cache-dir "setuptools>=68.0" && \
    pip install --no-cache-dir --no-deps --no-build-isolation -e . && \
    pip uninstall -y setuptools

# Grant darkrai ownership
RUN chown -R darkrai:darkrai /app

USER darkrai

ENV PYTHONUNBUFFERED=1 \
    APP_ENV=production

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health || exit 1

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]

