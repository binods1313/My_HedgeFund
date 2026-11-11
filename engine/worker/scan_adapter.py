"""Build a bounded advisory request from the scanner's closed snapshot."""

from __future__ import annotations

import json
import uuid

from engine.worker.pipe_client import exchange as pipe_exchange
from engine.worker.protocol_validation import (
    MAX_BARS, ProtocolError, bars_digest, brain_settings_digest,
    decode_request, decode_response,
)


def evaluate_snapshot(symbol, df, offset_seconds, mode, strategy_version,
                      settings, *, exchange=None):
    from engine.scan_cycle import _as_broker_epoch

    bars = []
    for row in df.tail(MAX_BARS).to_dict("records"):
        stamp = _as_broker_epoch(row["time"])
        if stamp is None:
            raise ProtocolError("invalid history timestamp")
        bars.append({
            "time": stamp - int(offset_seconds),
            "open": float(row["open"]), "high": float(row["high"]),
            "low": float(row["low"]), "close": float(row["close"]),
            "tick_volume": float(row["tick_volume"]),
        })
    if not bars:
        raise ProtocolError("empty history")
    request = {
        "version": 2, "request_id": uuid.uuid4().hex, "symbol": symbol,
        "bar_open_utc": bars[-1]["time"], "bars": bars,
        "input_hash": bars_digest(bars), "mode": mode,
        "strategy_version": strategy_version, "brain_settings": settings,
        "config_hash": brain_settings_digest(settings),
    }
    data = json.dumps(request, separators=(",", ":"), allow_nan=False).encode("utf-8")
    validated = decode_request(data)
    response = (exchange or pipe_exchange)(data)
    encoded = json.dumps(response, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return decode_response(encoded, validated)
