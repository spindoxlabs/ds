"""The trace collector's host ports sit below the kernel's ephemeral range.

Jaeger published 34318 (OTLP) and 36686 (UI), inside Linux's default
`ip_local_port_range` (32768–60999). During a stack start the host opens many
outbound connections, any of which can be given one of those ports as its local
end, and `docker compose up` then failed to bind with "address already in use"
while nothing was listening — measured twice on a cold start. The rule pinned
here is narrow on purpose: these two ports, and every place that names them.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
EPHEMERAL = range(32768, 61000)


def _jaeger_host_ports() -> list[int]:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    ports = compose["services"]["jaeger"]["ports"]
    return [int(str(p).split(":")[0]) for p in ports]


def test_jaeger_publishes_outside_the_ephemeral_range():
    ports = _jaeger_host_ports()
    assert ports and not [p for p in ports if p in EPHEMERAL], ports


def test_what_names_the_collector_names_its_published_ports():
    otlp, ui = _jaeger_host_ports()
    env = (ROOT / ".env.local").read_text(encoding="utf-8")
    assert f"OTEL_EXPORTER_OTLP_ENDPOINT=http://172.17.0.1:{otlp}" in env
    caddy = (ROOT / "services/caddy/Caddyfile").read_text(encoding="utf-8")
    assert f"reverse_proxy 172.17.0.1:{ui}" in caddy
