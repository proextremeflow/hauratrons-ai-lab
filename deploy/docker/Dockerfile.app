# syntax=docker/dockerfile:1.7
# Image for the api and worker services of Hauratrons AI Lab.
# Build context: repository root.
#   docker build -f deploy/docker/Dockerfile.app -t hauratrons-ai-lab-app .

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    HAL_DATA_DIR=/data \
    HAL_EXCHANGE_DIR=/exchange \
    HAL_WEB_DIR=/app/web \
    HAL_MASTER_KEY_FILE=/run/secrets/hal_master_key

# Unprivileged service account. The uid is fixed because the runner hands results back to it.
RUN groupadd --system --gid 10001 hal \
 && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin hal

WORKDIR /app

# Dependencies are installed only if every file matches its pinned SHA-256 hash.
COPY backend/requirements.lock /app/requirements.lock
RUN pip install --require-hashes --no-deps -r /app/requirements.lock

COPY backend/hal /app/hal
COPY web /app/web
COPY deploy/docker/hal-cli /usr/local/bin/hal-cli

# Mount points. Named volumes copy this ownership when they are first created.
RUN chmod 0755 /usr/local/bin/hal-cli \
 && python -m compileall -q /app/hal \
 && mkdir -p /data /exchange \
 && chown 10001:10001 /data /exchange \
 && chmod 0750 /data /exchange

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"]

CMD ["python", "-m", "uvicorn", "hal.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
