"""Length-prefixed protocol frames; this module does not authenticate peers."""

from __future__ import annotations

import struct
from typing import Any

from engine.worker.protocol_validation import (
    MAX_MESSAGE_BYTES,
    ProtocolError,
    decode_request,
    decode_response,
)

HEADER_BYTES = 4


def frame(payload: bytes) -> bytes:
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_MESSAGE_BYTES:
        raise ProtocolError("invalid frame payload length")
    return struct.pack("!I", len(payload)) + payload


def payload_size(header: bytes) -> int:
    if not isinstance(header, bytes) or len(header) != HEADER_BYTES:
        raise ProtocolError("invalid frame header")
    size = struct.unpack("!I", header)[0]
    if not 1 <= size <= MAX_MESSAGE_BYTES:
        raise ProtocolError("invalid frame payload length")
    return size


def _payload(data: bytes) -> bytes:
    if not isinstance(data, bytes) or len(data) < HEADER_BYTES:
        raise ProtocolError("invalid frame")
    size = payload_size(data[:HEADER_BYTES])
    if len(data) != HEADER_BYTES + size:
        raise ProtocolError("truncated or trailing frame data")
    return data[HEADER_BYTES:]


def decode_request_frame(data: bytes) -> dict[str, Any]:
    return decode_request(_payload(data))


def decode_response_frame(data: bytes, request: dict[str, Any]) -> dict[str, Any]:
    return decode_response(_payload(data), request)
