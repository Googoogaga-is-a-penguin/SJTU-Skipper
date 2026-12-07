from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


def parse_headers(raw: str) -> dict[str, str]:
    raw = raw.strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        headers = json.loads(raw)
        if not isinstance(headers, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in headers.items()
        ):
            raise ValueError("OTLP headers must be a JSON object of strings")
        return headers
    headers = {}
    for pair in raw.split(","):
        key, separator, value = pair.partition("=")
        if not separator or not key.strip():
            raise ValueError("OTLP headers must use Key=Value pairs")
        headers[key.strip()] = value.strip()
    return headers


@dataclass(frozen=True, slots=True)
class TelemetryConfig:
    enabled: bool = False
    endpoint: str = "http://127.0.0.1:4318"
    service_name: str = "sjtu-skipper"
    headers: dict[str, str] = field(default_factory=dict)
    traces: bool = True
    metrics: bool = True
    logs: bool = False
    export_interval_seconds: int = 30

    def to_runtime_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "endpoint": self.endpoint.rstrip("/"),
            "service_name": self.service_name,
            "headers": dict(self.headers),
            "traces": self.traces,
            "metrics": self.metrics,
            "logs": self.logs,
            "export_interval_ms": max(1, self.export_interval_seconds) * 1000,
        }
