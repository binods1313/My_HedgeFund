import json
import struct

import pytest

from engine.research_protocol import (
    MAX_MESSAGE_BYTES,
    ProtocolError,
    bars_digest,
    brain_settings_digest,
)
from engine.worker.frames import decode_request_frame, decode_response_frame, frame


def _request():
    bars = [{"time": 900, "open": 1.0, "high": 1.2, "low": 0.9,
             "close": 1.1, "tick_volume": 10}]
    settings = {"weights": {}, "min_confidence": 0.55}
    return {
        "version": 2, "request_id": "id-1", "symbol": "EURUSD",
        "bar_open_utc": 900, "input_hash": bars_digest(bars), "bars": bars,
        "mode": "primary", "strategy_version": "1.0.0",
        "brain_settings": settings, "config_hash": brain_settings_digest(settings),
    }


def _json(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


def test_request_roundtrip():
    request = _request()
    assert decode_request_frame(frame(_json(request))) == request


def test_response_roundtrip_and_matching():
    request = _request()
    response = {key: request[key] for key in
                ("version", "request_id", "symbol", "bar_open_utc",
                 "input_hash", "strategy_version", "config_hash")}
    response.update(direction="BUY", confidence=0.7, reasons=[], agents=[])
    assert decode_response_frame(frame(_json(response)), request) == response
    response["request_id"] = "other"
    with pytest.raises(ProtocolError):
        decode_response_frame(frame(_json(response)), request)


@pytest.mark.parametrize("data", [
    b"", b"\x00", struct.pack("!I", 0), struct.pack("!I", 2) + b"x",
    struct.pack("!I", 1) + b"xx", struct.pack("!I", MAX_MESSAGE_BYTES + 1),
    struct.pack("!I", 2) + b"\x80\x04",
])
def test_invalid_frame_rejected(data):
    with pytest.raises(ProtocolError):
        decode_request_frame(data)


def test_sender_rejects_empty_or_oversized_data():
    for data in (b"", b"x" * (MAX_MESSAGE_BYTES + 1)):
        with pytest.raises(ProtocolError):
            frame(data)
