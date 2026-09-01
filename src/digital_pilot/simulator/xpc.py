from __future__ import annotations

import asyncio
import socket
import struct
from typing import Protocol

from digital_pilot.settings import get_settings


class XpcConnectionError(RuntimeError):
    pass


class StateGateway(Protocol):
    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]: ...


class ReadOnlyXpcGateway:
    """Minimal XPlaneConnect GETD client.

    This class intentionally exposes no write, command, control, position, or pause API.
    """

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        timeout_s: float = 0.25,
        transport_batch_size: int = 100,
        connection_attempts: int = 2,
    ) -> None:
        if not 1 <= transport_batch_size <= 255:
            raise ValueError("transport_batch_size must be within 1..255")
        if not 1 <= connection_attempts <= 3:
            raise ValueError("connection_attempts must be within 1..3")
        settings = get_settings()
        self.host = host or settings.xpc_host
        self.port = settings.xpc_port if port is None else port
        self.timeout_s = timeout_s
        self.transport_batch_size = transport_batch_size
        self.connection_attempts = connection_attempts

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return await asyncio.to_thread(self._read_datarefs_sync, datarefs)

    @staticmethod
    def build_request(datarefs: tuple[str, ...]) -> bytes:
        if not datarefs or len(datarefs) > 255:
            raise ValueError("GETD requires 1..255 DataRefs")
        request = struct.pack("<4sxB", b"GETD", len(datarefs))
        for dataref in datarefs:
            encoded = dataref.encode("utf-8")
            if not encoded or len(encoded) > 255:
                raise ValueError(f"Invalid DataRef length: {dataref!r}")
            request += struct.pack(f"<B{len(encoded)}s", len(encoded), encoded)
        return request

    @staticmethod
    def parse_response(response: bytes, expected_count: int) -> tuple[tuple[float, ...], ...]:
        if len(response) < 6:
            raise XpcConnectionError(f"Malformed XPC response ({len(response)} bytes)")
        if response[:5] not in {b"RESP\x00", b"DREF\x00", b"GETD\x00"}:
            raise XpcConnectionError(f"Unexpected XPC response header: {response[:5]!r}")
        result_count = struct.unpack_from("B", response, 5)[0]
        if result_count != expected_count:
            raise XpcConnectionError(
                f"XPC returned {result_count} rows for {expected_count} DataRefs"
            )
        offset = 6
        rows: list[tuple[float, ...]] = []
        for _ in range(result_count):
            if offset >= len(response):
                raise XpcConnectionError("Truncated XPC row header")
            row_len = struct.unpack_from("B", response, offset)[0]
            offset += 1
            byte_count = row_len * 4
            if offset + byte_count > len(response):
                raise XpcConnectionError("Truncated XPC row data")
            rows.append(struct.unpack_from(f"<{row_len}f", response, offset))
            offset += byte_count
        if offset != len(response):
            raise XpcConnectionError(
                f"XPC response contains {len(response) - offset} trailing bytes"
            )
        return tuple(rows)

    def _read_datarefs_sync(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        if not datarefs or len(datarefs) > 255:
            raise ValueError("GETD requires 1..255 DataRefs")
        rows: list[tuple[float, ...]] = []
        for offset in range(0, len(datarefs), self.transport_batch_size):
            batch = datarefs[offset : offset + self.transport_batch_size]
            rows.extend(self._read_batch_sync(batch))
        return tuple(rows)

    def _read_batch_sync(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        request = self.build_request(datarefs)
        response: bytes | None = None
        last_error: TimeoutError | OSError | None = None
        for _ in range(self.connection_attempts):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
                    sock.settimeout(self.timeout_s)
                    sock.sendto(request, (self.host, self.port))
                    response = sock.recv(16384)
                break
            except (TimeoutError, OSError) as exc:
                last_error = exc
        if response is None:
            raise XpcConnectionError(
                f"No read-only XPC response from {self.host}:{self.port}: {last_error}"
            ) from last_error
        return self.parse_response(response, len(datarefs))
