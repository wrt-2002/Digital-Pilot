from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path
from typing import Any, cast

import pytest

from digital_pilot.cli import async_main, build_parser
from digital_pilot.perception import shadow_vision
from digital_pilot.telemetry import TelemetryEvent, TelemetryReplay

_AIRSPEED = "c172.airspeed_indicator"
_OIL_PRESSURE = "c172.oil_pressure_gauge"
_CHECK = "preflight.oil_pressure_check"


class _XpcReplay(asyncio.DatagramProtocol):
    def __init__(self, frames: tuple[tuple[float, float, bool], ...]) -> None:
        self.frames = frames
        self.packets: list[bytes] = []
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.packets.append(data)
        if data[:5] != b"GETD\x00":
            return

        time_s, oil_psi, paused = self.frames[min(len(self.packets), len(self.frames)) - 1]
        values = {
            "sim/time/total_running_time_sec": (time_s,),
            "sim/time/paused": (float(paused),),
            "sim/cockpit2/engine/indicators/oil_pressure_psi": (oil_psi,),
            "sim/flightmodel2/gear/tire_vertical_deflection_mtr": (0.0, 0.0, 0.0),
            "sim/cockpit2/gauges/actuators/barometer_setting_in_hg_pilot": (29.92,),
            "sim/weather/barometer_sealevel_inhg": (29.92,),
        }
        count = data[5]
        offset = 6
        response = bytearray(b"RESP\x00")
        response.append(count)
        for _ in range(count):
            size = data[offset]
            offset += 1
            dataref = data[offset : offset + size].decode()
            offset += size
            samples = values.get(dataref, (0.0,))
            response.extend(struct.pack(f"<B{len(samples)}f", len(samples), *samples))
        assert self.transport is not None
        self.transport.sendto(response, addr)


async def _run_shadow(
    output: Path,
    mode: str,
    fixation: str,
    frames: tuple[tuple[float, float, bool], ...],
) -> tuple[TelemetryEvent, TelemetryEvent, TelemetryEvent]:
    server = _XpcReplay(frames)
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: server, local_addr=("127.0.0.1", 0)
    )
    try:
        port = transport.get_extra_info("sockname")[1]
        args = build_parser().parse_args(
            [
                "run-shadow",
                "--source",
                "xpc",
                "--xpc-host",
                "127.0.0.1",
                "--xpc-port",
                str(port),
                "--duration-s",
                "0.001",
                "--output",
                str(output),
                "--vision-timing",
                mode,
                "--vision-initial-fixation",
                fixation,
            ]
        )
        assert await async_main(args) == 0
    finally:
        transport.close()

    assert server.packets and all(packet[:5] == b"GETD\x00" for packet in server.packets)
    (summary_path,) = output.glob("*/summary.json")
    summary: dict[str, Any] = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["simulator_writes"] == 0
    assert summary["manifest"]["run_mode"] == "shadow"
    replay = TelemetryReplay(summary_path.with_name("telemetry.jsonl"))
    replay.verify_run(summary["manifest"]["run_id"])
    events = replay.events()
    (request,) = (event for event in events if event.event_type == "vision.request")
    (delivery,) = (
        event
        for event in events
        if event.event_type == "perception.attend" and event.payload.get("request_id") is not None
    )
    (status,) = (
        event
        for event in events
        if event.event_type == "buffer.imaginal_change"
        and event.payload.get("step_id") == _CHECK
        and event.payload.get("visual_request_id") is not None
    )
    assert request.payload["object_id"] == delivery.payload["requested_object"] == _OIL_PRESSURE
    assert request.payload["request_id"] == delivery.payload["request_id"]
    assert delivery.causes == (request.event_id,)
    assert status.causes == (delivery.event_id,)
    assert events.index(request) < events.index(delivery) < events.index(status)
    assert status.payload["visual_request_id"] == delivery.payload["request_id"]
    assert status.payload["visual_received_at_ms"] >= delivery.payload["finished_at_ms"]
    assert status.payload["visual_sample_sequence"] == delivery.payload["snapshot_sequence"]
    assert status.payload["perceived"] == delivery.payload["value"]
    return request, delivery, status


_CHANGING_OIL = (
    (100.0, 99.0, False),  # Startup snapshot used by the legacy path.
    (100.0, 55.0, False),  # First independently sampled visual frame.
    (100.1, 62.0, False),
    (100.2, 68.0, False),
    (100.3, 77.0, False),
    (100.4, 88.0, False),
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "fixation", "finished_ms", "received_ms", "sequence", "oil_psi"),
    [
        ("emma", _OIL_PRESSURE, 13.8155, 100.0, 1, 55.0),
        ("fixed", _AIRSPEED, 85.0, 100.0, 1, 55.0),
        ("emma", _AIRSPEED, 245.8257, 300.0, 3, 68.0),
    ],
)
async def test_shadow_delivers_dynamic_visual_evidence_to_existing_imaginal_action(
    tmp_path: Path,
    mode: str,
    fixation: str,
    finished_ms: float,
    received_ms: float,
    sequence: int,
    oil_psi: float,
) -> None:
    request, delivery, status = await _run_shadow(tmp_path, mode, fixation, _CHANGING_OIL)
    assert request.payload["mode"] == mode
    assert request.payload["initial_fixation"] == fixation
    _assert_time(delivery, "finished_at_ms", finished_ms)
    _assert_time(delivery, "received_at_ms", received_ms)
    _assert_time(delivery, "processing_lag_ms", received_ms - finished_ms)
    assert delivery.payload["snapshot_sequence"] == sequence
    assert status.payload["perceived"] == oil_psi
    assert status.payload["visual_failure"] is None


def _assert_time(event: TelemetryEvent, key: str, expected_ms: float) -> None:
    assert event.payload[key] == pytest.approx(expected_ms, abs=0.02)


@pytest.mark.asyncio
async def test_shadow_does_not_count_a_paused_interval(tmp_path: Path) -> None:
    _, delivery, status = await _run_shadow(
        tmp_path,
        "fixed",
        _AIRSPEED,
        (
            (100.0, 99.0, False),
            (100.0, 55.0, False),
            (100.3, 77.0, True),
            (100.5, 62.0, False),
            (100.6, 68.0, False),
            (100.7, 88.0, False),
        ),
    )
    _assert_time(delivery, "received_at_ms", 100.0)
    assert status.payload["perceived"] == 62.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("frames", "failure"),
    [
        (
            (
                (100.0, 99.0, False),
                (100.0, 255.0, False),
                (100.1, 62.0, False),
                (100.2, 68.0, False),
            ),
            "sample_invalid",
        ),
        (
            ((100.0, 99.0, False), (100.0, 55.0, False), (99.9, 62.0, False), (100.2, 68.0, False)),
            "simulator_clock_regressed",
        ),
        (((100.0, 55.0, False),), "wait_timeout"),
    ],
)
async def test_shadow_failure_has_no_snapshot_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    frames: tuple[tuple[float, float, bool], ...],
    failure: str,
) -> None:
    monkeypatch.setattr(shadow_vision, "_XPC_WAIT_TIMEOUT_S", 0.5)
    _, delivery, status = await _run_shadow(tmp_path, "fixed", _AIRSPEED, frames)
    assert delivery.payload["found"] is False
    assert delivery.payload["failure"] == failure
    assert status.payload["visual_failure"] == failure
    assert status.payload["perceived"] is None
