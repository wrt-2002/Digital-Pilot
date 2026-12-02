"""Passive recording at model boundaries. No simulator or controller dependencies."""

from __future__ import annotations

import json
import logging
import math
import os
import time
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from typing import Any, TypedDict
from uuid import uuid4

from digital_pilot import __version__
from digital_pilot.types import AircraftStateSnapshot

SCHEMA_VERSION = 1
_LOGGER = logging.getLogger(__name__)
_current: ContextVar[BehaviorRecorder | None] = ContextVar("behavior_recorder", default=None)
_scope: ContextVar[BehaviorSpan | None] = ContextVar("behavior_span", default=None)
_packet: ContextVar[dict[str, Any] | None] = ContextVar("behavior_packet", default=None)


@dataclass(frozen=True)
class FrameTime:
    sequence: int
    simulator_time_s: float | None
    active_simulator_s: float | None
    clock_segment: int
    clock_status: str


class _ModelTime(TypedDict):
    frame: FrameTime | None
    phase_id: int | None
    model_clock: str
    model_time_ms: float | None


class BehaviorRecorder:
    def __init__(
        self,
        run_dir: Path,
        run_id: str,
        entrypoint: str,
        metadata: Mapping[str, Any],
        *,
        queue_size: int = 8192,
        close_timeout_s: float = 5.0,
    ) -> None:
        self.capture_id = uuid4().hex
        self.directory = run_dir / "behavior" / self.capture_id
        self.run_id = run_id
        self.entrypoint = entrypoint
        self.metadata = dict(metadata)
        self.close_timeout_s = close_timeout_s
        self.started_utc = datetime.now(UTC)
        self.started_ns = time.monotonic_ns()
        self.queue: Queue[dict[str, Any]] = Queue(maxsize=queue_size)
        self.stopping = Event()
        self.timed_out = Event()
        self.lock = Lock()
        self.thread = Thread(target=self._worker, name="pilot-behavior", daemon=True)
        self.sequence = 0
        self.dropped: Counter[str] = Counter()
        self.writer_error: str | None = None
        self.written: Counter[str] = Counter()
        self.frame_time: FrameTime | None = None
        self.paused = False
        self.phase: BehaviorSpan | None = None
        self.subtask: BehaviorSpan | None = None
        self.root: BehaviorSpan | None = None
        self.vision_spans: dict[tuple[str, str, int], int | None] = {}
        self.action_attempts: Counter[tuple[int | None, str]] = Counter()

    def frame(self, snapshot: AircraftStateSnapshot) -> FrameTime:
        previous = self.frame_time
        raw = (
            None if "simulator.time_s" in snapshot.stale_signals else snapshot.simulator_time_s
        )
        now = raw if raw is not None and math.isfinite(raw) else None
        paused = snapshot.signals.get("simulator.paused") is True
        if previous and snapshot.sequence == previous.sequence and now == previous.simulator_time_s:
            return previous
        segment = previous.clock_segment if previous else 0
        active = 0.0 if now is not None else None
        status = "paused" if paused else "available"
        if now is None:
            status = "missing"
            if previous and previous.simulator_time_s is not None:
                segment += 1
        elif previous:
            prior = previous.simulator_time_s
            if prior is None or now < prior or snapshot.sequence < previous.sequence:
                segment += 1
                status = "resumed" if prior is None else "regressed"
            else:
                active = previous.active_simulator_s
                if not paused and not self.paused:
                    active = (active or 0.0) + (now - prior)
        self.frame_time = FrameTime(snapshot.sequence, now, active, segment, status)
        self.paused = paused
        return self.frame_time

    def note(
        self,
        category: str,
        name: str,
        data: dict[str, Any],
        *,
        edge: str = "point",
        span_id: int | None = None,
        parent_id: int | None = None,
        phase_id: int | None = None,
        frame: FrameTime | None = None,
        model_clock: str | None = None,
        model_time_ms: float | None = None,
    ) -> int | None:
        with self.lock:
            if self.stopping.is_set():
                return None
            self.sequence += 1
            seq = self.sequence
            scope = _scope.get()
            phase = self.phase
            context_id = scope.identifier if scope and scope.recorder is self else None
            if scope is self.root and edge == "point":
                parent = self.subtask or phase or scope
                context_id = parent.identifier if parent else None
            if context_id == span_id and edge == "end":
                context_id = None
            phase_id = phase_id if phase_id is not None else (phase.identifier if phase else None)
            event = {
                "schema_version": SCHEMA_VERSION,
                "run_id": self.run_id,
                "capture_id": self.capture_id,
                "sequence": seq,
                "category": category,
                "name": name,
                "edge": edge,
                "span_id": seq if edge == "begin" else span_id,
                "parent_id": parent_id if parent_id is not None else context_id,
                "phase_id": phase_id,
                "monotonic_ns": time.monotonic_ns(),
                "frame": frame if frame is not None else self.frame_time,
                "model_clock": model_clock,
                "model_time_ms": model_time_ms,
                "data": data,
            }
            try:
                self.queue.put_nowait(event)
            except Full:
                self.dropped[category] += 1
            return seq

    def switch_phase(self, phase: str, *, previous_status: str = "completed", **data: Any) -> None:
        if self.phase and self.phase.name == phase:
            return
        self.end_phase(previous_status)
        self.phase = BehaviorSpan(self, "task", phase, {"task_kind": "phase", **data})

    def end_phase(self, status: str) -> None:
        self.end_subtask(status)
        if self.phase:
            self.phase.finish(status)
            self.phase = None

    def switch_subtask(self, name: str) -> None:
        if self.subtask and self.subtask.name == name:
            return
        self.end_subtask("completed")
        self.subtask = BehaviorSpan(
            self, "task", name, {"task_kind": "subtask"}, parent=self.phase
        )

    def end_subtask(self, status: str) -> None:
        if self.subtask:
            self.subtask.finish(status)
            self.subtask = None

    def vision(
        self,
        source: str,
        edge: str,
        request_id: int,
        model_time_ms: float | None,
        data: dict[str, Any],
        *,
        frame: FrameTime | None = None,
        phase_id: int | None = None,
    ) -> None:
        name = (
            "vision.ias_judgment" if edge in {"judgment_start", "decision", "judgment_cancel"}
            else "visual_observation"
        )
        key = (source, name, request_id)
        model: _ModelTime = {
            "frame": frame,
            "phase_id": phase_id,
            "model_clock": source,
            "model_time_ms": model_time_ms,
        }
        payload = {"source": source, "request_id": request_id, **data}
        if edge in {"request", "judgment_start"}:
            self.vision_spans[key] = self.note(
                "cognition", name, payload, edge="begin", **model
            )
        elif edge in {"delivery", "decision", "judgment_cancel"} and key in self.vision_spans:
            identifier = self.vision_spans.pop(key)
            self.note(
                "cognition", name, payload, edge="end",
                span_id=identifier, **model,
            )
        else:
            self.note("cognition", f"vision.{edge}", payload, **model)

    def _write_events(self) -> None:
        directory = _io_path(self.directory)
        directory.mkdir(parents=True, exist_ok=False)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "capture_id": self.capture_id,
            "run_id": self.run_id,
            "entrypoint": self.entrypoint,
            "software_version": __version__,
            "started_utc": self.started_utc.isoformat(),
            "started_monotonic_ns": self.started_ns,
            "metadata": self.metadata,
        }
        _write_json(directory / "manifest.json", manifest)
        with (directory / "events.jsonl").open("x", encoding="utf-8") as stream:
            while not (self.stopping.is_set() and self.queue.empty()):
                try:
                    event = self.queue.get(timeout=0.05)
                except Empty:
                    continue
                if event["frame"] is not None:
                    event["frame"] = asdict(event["frame"])
                try:
                    line = json.dumps(_json_value(event), ensure_ascii=False, allow_nan=False)
                except (TypeError, ValueError) as exc:
                    event.update(
                        category="capture_issue",
                        name="event_serialization",
                        data={"error_type": type(exc).__name__, "original_name": event["name"]},
                    )
                    line = json.dumps(event, ensure_ascii=False, allow_nan=False)
                stream.write(line)
                stream.write("\n")
                self.written[event["category"]] += 1

    def _worker(self) -> None:
        from digital_pilot.behavior_export import export_behavior

        try:
            self._write_events()
            exported = export_behavior(self.directory)
        except Exception as exc:
            self.writer_error = f"{type(exc).__name__}: {exc}"
            exported = {}
        try:
            with self.lock:
                emitted = self.sequence
                dropped = dict(self.dropped)
            incomplete = bool(
                dropped or self.writer_error or self.timed_out.is_set()
                or sum(self.written.values()) != emitted or exported.get("issues")
            )
            _write_json(
                self.directory / "summary.json",
                {
                    "capture_id": self.capture_id,
                    "run_id": self.run_id,
                    "schema_version": SCHEMA_VERSION,
                    "status": "incomplete" if incomplete else "complete",
                    "emitted": emitted,
                    "written_by_category": dict(self.written),
                    "dropped_by_category": dropped,
                    "writer_error": self.writer_error,
                    "close_timed_out": self.timed_out.is_set(),
                    "writer_finished_utc": datetime.now(UTC).isoformat(),
                    **exported,
                },
            )
        except Exception as exc:
            self.writer_error = self.writer_error or f"{type(exc).__name__}: {exc}"


def _json_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _json_value(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _io_path(path: Path) -> Path:
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\?\\"):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def _write_json(path: Path, data: Any) -> None:
    path = _io_path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(_json_value(data), ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    temporary.replace(path)


class BehaviorSpan:
    def __init__(
        self,
        recorder: BehaviorRecorder,
        category: str,
        name: str,
        data: dict[str, Any],
        *,
        parent: BehaviorSpan | None = None,
    ) -> None:
        self.recorder = recorder
        self.category = category
        self.name = name
        self.parent = parent or _scope.get()
        self.identifier: int | None = recorder.note(
            category, name, data, edge="begin",
            parent_id=self.parent.identifier if self.parent else None,
        )
        self.details: dict[str, Any] = {}

    def finish(self, status: str, **data: Any) -> None:
        self.recorder.note(
            self.category,
            self.name,
            {"status": status, **self.details, **data},
            edge="end",
            span_id=self.identifier,
            parent_id=self.parent.identifier if self.parent else None,
        )


def current() -> BehaviorRecorder | None:
    return _current.get()


def frame(snapshot: AircraftStateSnapshot) -> None:
    if recorder := current():
        recorder.frame(snapshot)


def phase(name: str, **data: Any) -> None:
    if recorder := current():
        recorder.switch_phase(name, **data)


def end_phase() -> None:
    if recorder := current():
        recorder.end_phase("completed")


def subtask(name: str) -> None:
    if recorder := current():
        recorder.switch_subtask(name)


def point(category: str, name: str, **data: Any) -> int | None:
    if recorder := current():
        return recorder.note(category, name, data)
    return None


def annotation(**data: Any) -> None:
    if span := _scope.get():
        span.details.update(data)


def enclosing(category: str) -> BehaviorSpan | None:
    active = _scope.get()
    while active and active.category != category:
        active = active.parent
    return active


def packet_sent() -> None:
    if data := _packet.get():
        point("transport", "sent", **data)


@contextmanager
def transmission(
    category: str, target: str, values: Any, operation: str = "write", **data: Any
) -> Iterator[None]:
    if current() is None:
        yield
        return
    packet = {"target": target, "output": values, "operation": operation}
    active = _scope.get()
    scope: AbstractContextManager[BehaviorSpan | None]
    if active and active.category in ("discrete", "continuous"):
        scope = nullcontext()
    else:
        scope = span(category, target, target=values, operation=operation, **data)
    with scope:
        token = _packet.set(packet)
        try:
            point("transport", "attempt", **packet)
            yield
        except BaseException as exc:
            point("transport", "failed", **packet, error_type=type(exc).__name__)
            raise
        finally:
            _packet.reset(token)


@contextmanager
def span(category: str, name: str, **data: Any) -> Iterator[BehaviorSpan | None]:
    recorder = current()
    if recorder is None:
        yield None
        return
    parent = _scope.get()
    if parent is recorder.root:
        parent = recorder.subtask or recorder.phase or parent
    if category == "discrete" and "attempt" not in data and "action_id" in data:
        phase_id = recorder.phase.identifier if recorder.phase else None
        key = (phase_id, data["action_id"])
        recorder.action_attempts[key] += 1
        data["attempt"] = recorder.action_attempts[key]
    active = BehaviorSpan(recorder, category, name, data, parent=parent)
    token = _scope.set(active)
    try:
        yield active
    except BaseException as exc:
        active.finish("cancelled" if type(exc).__name__ == "CancelledError" else "failed",
                      error_type=type(exc).__name__, reason=str(exc))
        raise
    else:
        active.finish("completed")
    finally:
        _scope.reset(token)


@contextmanager
def capture(
    run_dir: Path,
    run_id: str,
    entrypoint: str,
    *,
    enabled: bool = True,
    queue_size: int = 8192,
    close_timeout_s: float = 5.0,
    **metadata: Any,
) -> Iterator[BehaviorRecorder | None]:
    if not enabled:
        yield None
        return
    if queue_size < 1 or close_timeout_s < 0:
        raise ValueError("Behavior capture requires a bounded queue and nonnegative close timeout")
    try:
        recorder = BehaviorRecorder(
            run_dir, run_id, entrypoint, metadata,
            queue_size=queue_size, close_timeout_s=close_timeout_s,
        )
        recorder.thread.start()
    except Exception:
        _LOGGER.warning("Unable to start behavior recorder for %s", run_id, exc_info=True)
        yield None
        return
    token = _current.set(recorder)
    scope_token = _scope.set(None)
    try:
        with span("task", entrypoint, task_kind="run") as root:
            recorder.root = root
            try:
                yield recorder
            finally:
                outcome = root.details.get("run_status") if root else None
                status = "ended" if outcome in {
                    "PASS", "COMPLETED_WITH_DEVIATIONS", "COMPLETED_MEASUREMENTS"
                } else "interrupted"
                recorder.end_phase(status)
    finally:
        _scope.reset(scope_token)
        _current.reset(token)
        with recorder.lock:
            recorder.stopping.set()
        recorder.thread.join(recorder.close_timeout_s)
        if recorder.thread.is_alive():
            recorder.timed_out.set()
            _LOGGER.warning("Behavior writer did not close in time for %s", run_id)
        elif recorder.writer_error:
            _LOGGER.warning(
                "Behavior recording incomplete for %s: %s", run_id, recorder.writer_error
            )
