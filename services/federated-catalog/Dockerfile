# Build context: repo root
FROM python:3.15-slim AS builder
WORKDIR /build

COPY --from=ghcr.io/astral-sh/uv:0.9.21 /uv /usr/local/bin/uv

# Shared libraries first, installed BY PATH so they land non-editable: the
# runtime stage carries only /opt/venv, and an editable install leaves a .pth
# pointing at a /build that no longer exists there.
# Every version comes from this unit's uv.lock, the one its tests ran against,
# as `services/dataset-api-mock/Dockerfile` explains: `uv export --frozen` reads
# the lock without resolving, `--no-emit-local` leaves the ds libs to the path
# installs below, and `-c` holds their own dependencies to the same pins.
# Resolving `pyproject.toml` here instead took whatever was newest on build day.
COPY services/federated-catalog/pyproject.toml services/federated-catalog/uv.lock /build/svc/
RUN cd /build/svc && \
    uv export --frozen --no-dev --no-emit-project --no-emit-local --no-hashes \
      -o /build/requirements.lock.txt
COPY libs/ds-auth/ /build/ds-auth/
COPY libs/governance/ /build/governance/
COPY libs/ds-obs/ /build/ds-obs/
RUN uv venv /opt/venv && \
    uv pip install --python /opt/venv/bin/python \
      -r /build/requirements.lock.txt -c /build/requirements.lock.txt \
      /build/ds-auth /build/governance '/build/ds-obs[tracing]'


# The service itself, installed as a package rather than carried on PYTHONPATH.
# That is what puts the `fc-cli` console script in /opt/venv/bin — the image
# declared the entry point in pyproject.toml and then never installed the
# distribution that defines it, so `docker exec … fc-cli` was "not found" in
# every deployed container while working in every checkout.
COPY services/federated-catalog/pyproject.toml /build/
COPY services/federated-catalog/src/ /build/src/
COPY services/federated-catalog/README.md /build/
RUN uv pip install --python /opt/venv/bin/python --no-sources --no-deps /build && \
    uv pip check --python /opt/venv/bin/python

FROM python:3.15-slim AS runtime
LABEL org.opencontainers.image.description="ds-federated-catalog — DCAT-AP federated catalog crawler"

WORKDIR /app
# uid/gid pinned: kubelet cannot verify runAsNonRoot against a named USER
RUN groupadd -r -g 10001 app && useradd -r -u 10001 -g app -d /app app

COPY --from=builder /opt/venv /opt/venv

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER app
EXPOSE 30003
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:30003/health')"

CMD ["uvicorn", "federated_catalog.main:app", "--host", "0.0.0.0", "--port", "30003", "--workers", "1"]
