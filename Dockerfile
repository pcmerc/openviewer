# syntax=docker/dockerfile:1
#
# OpenViewer image: web UI + API in one container, running as a non-root user.
#
#   docker build -t openviewer .
#   docker run --rm openviewer alembic upgrade head   # migrations (deploy step)
#
# Release images are built by .github/workflows/ci.yml for linux/amd64
# and linux/arm64 and published to ghcr.io/pcmerc/openviewer.

# Base images can be pointed at a mirror (e.g. an ECR pull-through cache).
ARG NODE_IMAGE=node:22-alpine
ARG PYTHON_IMAGE=python:3.13-slim

# ---- web UI: built once on the build host; the output is architecture-independent ----
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Python dependencies, installed from the hash-locked requirements ----
FROM ${PYTHON_IMAGE} AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY backend/requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --require-hashes --only-binary=:all: -r /tmp/requirements.txt \
 && /opt/venv/bin/pip uninstall -y pip

# ---- runtime ----
FROM ${PYTHON_IMAGE}
ARG VERSION=dev
ARG REVISION=
# ffmpeg converts video that browsers cannot play (off until OV_VIDEO_CONVERT_DIR
# is set). It is a separate program under its own licence (GPL, as Debian builds
# it). For an image without it: --build-arg WITH_FFMPEG=false
ARG WITH_FFMPEG=true
LABEL org.opencontainers.image.title="OpenViewer" \
      org.opencontainers.image.description="Web-based EEG study review with SSO, trends and collaborative comments" \
      org.opencontainers.image.source="https://github.com/pcmerc/openviewer" \
      org.opencontainers.image.licenses="GPL-3.0-only" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"

# Pick up Debian security fixes published since the base image was built, and
# drop the system pip: nothing is installed at runtime.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && if [ "$WITH_FFMPEG" = "true" ]; then apt-get install -y --no-install-recommends ffmpeg; fi \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip \
 && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin openviewer

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    OV_STATIC_DIR=/app/static \
    OV_VERSION=${VERSION} \
    OV_REVISION=${REVISION}

WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
COPY backend/alembic.ini ./
COPY backend/app ./app
COPY --from=web /web/dist ./static

# Files stay owned by root and read-only to the app user; the container also
# runs with a read-only root filesystem.
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
# Set FORWARDED_ALLOW_IPS to the load balancer subnets so client IPs in the audit log are correct.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--timeout-graceful-shutdown", "20"]
