import json

import pandas as pd
import pytest

from engine.worker.protocol_validation import ProtocolError, decode_request
from engine.worker.scan_adapter import evaluate_snapshot


def _history():
    return pd.DataFrame([
        {"time": 7200 + 900 * i, "open": 1.0, "high": 1.2,
         "low": 0.9, "close": 1.1, "tick_volume": 10}
        for i in range(210)
    ])


def _reply(data, change=None):
    request = decode_request(data)
    reply = {key: request[key] for key in (
        "version", "request_id", "symbol", "bar_open_utc", "input_hash",
        "strategy_version", "config_hash")}
    reply.update(direction="BUY", confidence=0.8, reasons=["CONSENSUS"], agents=[])
    if change:
        reply.update(change)
    return reply


def test_snapshot_converts_broker_time_and_binds_configuration():
    seen = []

    def exchange(data):
        seen.append(decode_request(data))
        return _reply(data)

    response = evaluate_snapshot(
        "EURUSD", _history(), 3600, "primary", "1.0.0",
        {"weights": {"02": 0.4}, "min_confidence": 0.7}, exchange=exchange,
    )
    assert response["direction"] == "BUY"
    assert seen[0]["bars"][0]["time"] == 3600
    assert seen[0]["bar_open_utc"] == 7200 + 900 * 209 - 3600
    assert seen[0]["brain_settings"]["weights"] == {"02": 0.4}


@pytest.mark.parametrize("change", [
    {"symbol": "XAUUSD"}, {"bar_open_utc": 900}, {"input_hash": "0" * 64},
    {"request_id": "stale"}, {"config_hash": "0" * 64},
    {"direction": "BUY", "approval": True}, {"confidence": float("nan")},
])
def test_untrusted_client_response_is_revalidated(change):
    with pytest.raises((ProtocolError, ValueError)):
        evaluate_snapshot(
            "EURUSD", _history(), 3600, "primary", "1.0.0",
            {"weights": {}, "min_confidence": 0.5},
            exchange=lambda data: _reply(data, change),
        )
