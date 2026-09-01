from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class TelemetryEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    run_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    event_type: str
    module: str
    payload: dict[str, Any] = Field(default_factory=dict)
    causes: tuple[str, ...] = ()


class TelemetrySink(Protocol):
    def emit(self, event: TelemetryEvent) -> None: ...


class InMemoryTelemetry:
    def __init__(self) -> None:
        self.events: list[TelemetryEvent] = []

    def emit(self, event: TelemetryEvent) -> None:
        self.events.append(event)


class JsonlTelemetry:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path

    def emit(self, event: TelemetryEvent) -> None:
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event.model_dump(mode="json"), ensure_ascii=False) + "\n")


class CompositeTelemetry:
    def __init__(self, *sinks: TelemetrySink) -> None:
        self.sinks = sinks
        self.failures: list[Exception] = []

    @property
    def degraded(self) -> bool:
        return bool(self.failures)

    def emit(self, event: TelemetryEvent) -> None:
        successful = 0
        for sink in self.sinks:
            try:
                sink.emit(event)
                successful += 1
            except Exception as exc:
                self.failures.append(exc)
        if successful == 0:
            raise OSError("All telemetry sinks failed") from (
                self.failures[-1] if self.failures else None
            )


class TelemetryReplay:
    """Deterministic event reader; replay never re-executes simulator writes."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def events(self) -> tuple[TelemetryEvent, ...]:
        parsed: list[TelemetryEvent] = []
        with self.path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    parsed.append(TelemetryEvent.model_validate_json(line))
        return tuple(parsed)

    def verify_run(self, run_id: str) -> None:
        events = self.events()
        if not events or events[0].event_type != "run.manifest":
            raise ValueError("Telemetry does not begin with an immutable run manifest")
        if any(event.run_id != run_id for event in events):
            raise ValueError("Telemetry contains events from another run")
        if any(event.payload.get("xpc_write") is True for event in events):
            raise ValueError("Phase-1 replay refuses telemetry containing XPC writes")
