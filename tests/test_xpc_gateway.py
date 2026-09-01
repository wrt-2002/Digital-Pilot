from __future__ import annotations

import struct

import pytest

from digital_pilot.simulator.xpc import ReadOnlyXpcGateway, XpcConnectionError


def _response(*rows: tuple[float, ...], header: bytes = b"RESP\x00") -> bytes:
    packet = header + bytes([len(rows)])
    for row in rows:
        packet += bytes([len(row)]) + struct.pack(f"<{len(row)}f", *row)
    return packet


def test_xpc_parses_v121_response_and_rejects_trailing_bytes() -> None:
    packet = _response((1.25,), (2.0, 3.0))
    assert ReadOnlyXpcGateway.parse_response(packet, 2) == ((1.25,), (2.0, 3.0))
    with pytest.raises(XpcConnectionError, match="trailing"):
        ReadOnlyXpcGateway.parse_response(packet + b"x", 2)


@pytest.mark.parametrize(
    ("packet", "message"),
    [
        (b"RESP\x00", "Malformed"),
        (_response((1.0,), header=b"NOPE\x00"), "header"),
        (_response((1.0,))[:-1], "Truncated"),
        (_response((1.0,)), "rows"),
    ],
)
def test_xpc_rejects_malformed_packets(packet: bytes, message: str) -> None:
    expected = 2 if message == "rows" else 1
    with pytest.raises(XpcConnectionError, match=message):
        ReadOnlyXpcGateway.parse_response(packet, expected)


def test_getd_batch_boundary_is_fail_closed() -> None:
    refs = tuple(f"sim/test/{index}" for index in range(255))
    request = ReadOnlyXpcGateway.build_request(refs)
    assert request.startswith(b"GETD\x00\xff")
    with pytest.raises(ValueError, match="1..255"):
        ReadOnlyXpcGateway.build_request(refs + ("sim/test/overflow",))
    with pytest.raises(ValueError, match="Invalid DataRef"):
        ReadOnlyXpcGateway.build_request(("",))


class _FakeSocket:
    def __init__(self, response: bytes | None) -> None:
        self.response = response
        self.sent: bytes | None = None

    def __enter__(self) -> _FakeSocket:
        return self

    def __exit__(self, *args: object) -> None:
        del args

    def settimeout(self, timeout: float) -> None:
        assert timeout > 0

    def sendto(self, packet: bytes, address: tuple[str, int]) -> None:
        assert address == ("127.0.0.1", 49009)
        self.sent = packet

    def recv(self, size: int) -> bytes:
        assert size == 16384
        if self.response is None:
            raise TimeoutError("timeout")
        return self.response


def test_gateway_socket_path_is_read_only_and_wraps_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSocket(_response((42.0,)))
    monkeypatch.setattr("digital_pilot.simulator.xpc.socket.socket", lambda *_: fake)
    assert ReadOnlyXpcGateway()._read_datarefs_sync(("sim/time/test",)) == ((42.0,),)
    assert fake.sent is not None and fake.sent.startswith(b"GETD\x00")

    monkeypatch.setattr("digital_pilot.simulator.xpc.socket.socket", lambda *_: _FakeSocket(None))
    with pytest.raises(XpcConnectionError, match="No read-only"):
        ReadOnlyXpcGateway()._read_datarefs_sync(("sim/time/test",))


def test_gateway_retries_one_transient_socket_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sockets = iter((_FakeSocket(None), _FakeSocket(_response((42.0,)))))
    monkeypatch.setattr("digital_pilot.simulator.xpc.socket.socket", lambda *_: next(sockets))
    gateway = ReadOnlyXpcGateway(connection_attempts=2)
    assert gateway._read_datarefs_sync(("sim/time/test",)) == ((42.0,),)
    with pytest.raises(ValueError, match="connection_attempts"):
        ReadOnlyXpcGateway(connection_attempts=4)


def test_xpc_legacy_headers_and_truncated_row_header() -> None:
    assert ReadOnlyXpcGateway.parse_response(_response((1.0,), header=b"DREF\x00"), 1)
    assert ReadOnlyXpcGateway.parse_response(_response((1.0,), header=b"GETD\x00"), 1)
    with pytest.raises(XpcConnectionError, match="row header"):
        ReadOnlyXpcGateway.parse_response(b"RESP\x00\x01", 1)


def test_gateway_splits_protocol_maximum_into_stable_transport_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = ReadOnlyXpcGateway(transport_batch_size=100)
    batch_sizes: list[int] = []

    def fake_batch(datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        batch_sizes.append(len(datarefs))
        return tuple((0.0,) for _ in datarefs)

    monkeypatch.setattr(gateway, "_read_batch_sync", fake_batch)
    rows = gateway._read_datarefs_sync(tuple(f"sim/test/{index}" for index in range(255)))
    assert len(rows) == 255
    assert batch_sizes == [100, 100, 55]
    with pytest.raises(ValueError, match="transport_batch_size"):
        ReadOnlyXpcGateway(transport_batch_size=256)
