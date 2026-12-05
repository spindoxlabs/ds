# Build context: repo root
FROM python:3.12-slim AS builder
WORKDIR /build

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Shared libraries (local path deps) — ds_auth.ServiceTokenProvider, and
# ds.governance for the `/internal/dataplane/authorize` decision shape.
#
# Installed BY PATH so they land non-editable: the runtime stage carries only
# /opt/venv, and an editable install leaves a .pth pointing at a /build that no
# longer exists there.
#
# Every version comes from this unit's uv.lock — the one its tests ran
# against. Resolving pyproject.toml afresh at build time took whatever was
# newest that day: FastAPI 0.165.1 against a lock of 0.139.0, whose own
# telemetry raised on every request and left the image unhealthy.
# `uv export --frozen` reads the lock without resolving and without needing the
# path dependencies; `--no-emit-local` leaves them to the path installs, and
# `-c` holds their own dependencies to the same pins.
COPY services/dataset-api-mock/pyproject.toml services/dataset-api-mock/uv.lock /build/svc/
RUN cd /build/svc && \
    uv export --frozen --no-dev --no-emit-project --no-emit-local --no-hashes \
      -o /build/requirements.lock.txt
COPY libs/ds-auth/ /build/ds-auth/
COPY libs/governance/ /build/governance/
COPY libs/ds-obs/ /build/ds-obs/
RUN uv venv /opt/venv && \
    uv pip install --python /opt/venv/bin/python \
      -r /build/requirements.lock.txt -c /build/requirements.lock.txt \
      /build/ds-auth /build/governance /build/ds-obs

FROM python:3.12-slim AS runtime
LABEL org.opencontainers.image.description="mock dataset-api for standalone dataspace tests"

WORKDIR /app
RUN groupadd -r app && useradd -r -g app -d /app app

COPY --from=builder /opt/venv /opt/venv
COPY services/dataset-api-mock/src/ src/

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="/app/src"

USER app
EXPOSE 30002
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:30002/health')"

CMD ["uvicorn", "dataset_api_mock.main:app", "--host", "0.0.0.0", "--port", "30002"]
