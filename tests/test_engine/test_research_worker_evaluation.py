import json
import socket
import subprocess
import sys

import pytest

from engine.research_protocol import (
    ProtocolError, bars_digest, brain_settings_digest, decode_response,
)
from engine.worker.evaluation import evaluate_snapshot


def _request():
    bars = [
        {"time": 900 * (i + 1), "open": 1 + i * 0.001,
         "high": 1.002 + i * 0.001, "low": 0.999 + i * 0.001,
         "close": 1.001 + i * 0.001, "tick_volume": 10}
        for i in range(100)
    ]
    settings = {"weights": {}, "min_confidence": 0.55}
    return {
        "version": 2, "request_id": "request-1", "symbol": "EURUSD",
        "bar_open_utc": bars[-1]["time"], "input_hash": bars_digest(bars),
        "bars": bars, "mode": "shadow", "strategy_version": "1.0.0",
        "brain_settings": settings, "config_hash": brain_settings_digest(settings),
    }


def _wire(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def test_snapshot_evaluates_without_provider_calls(monkeypatch):
    from engine.research import providers

    def forbidden(*args, **kwargs):
        raise AssertionError("provider call forbidden")

    monkeypatch.setattr(providers, "fetch_events", forbidden)
    monkeypatch.setattr(providers, "fetch_sentiment", forbidden)
    monkeypatch.setattr(providers, "fetch_fundamentals", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    request = _request()
    result = decode_response(evaluate_snapshot(_wire(request)), request)
    assert result["direction"] in ("BUY", "SELL", "HOLD")
    assert result["agents"]
    assert all(set(a) == {"agent", "label", "score", "confidence"}
               for a in result["agents"])


def test_bad_request_does_not_evaluate(monkeypatch):
    from engine.research.brain import Brain

    def forbidden(*args, **kwargs):
        raise AssertionError("brain must not run")

    monkeypatch.setattr(Brain, "evaluate", forbidden)
    request = _request()
    request["approval"] = True
    with pytest.raises(ProtocolError):
        evaluate_snapshot(_wire(request))


def test_worker_runtime_does_not_import_execution_modules():
    script = """
import json, sys
from engine.research_protocol import bars_digest, brain_settings_digest
from engine.worker.evaluation import evaluate_snapshot
bars = [{"time": 900, "open": 1.0, "high": 1.2, "low": 0.9,
         "close": 1.1, "tick_volume": 10}]
settings = {"weights": {}, "min_confidence": 0.55}
request = {"version": 2, "request_id": "r", "symbol": "EURUSD",
           "bar_open_utc": 900, "input_hash": bars_digest(bars),
           "bars": bars, "mode": "shadow", "strategy_version": "1.0.0",
           "brain_settings": settings, "config_hash": brain_settings_digest(settings)}
evaluate_snapshot(json.dumps(request).encode())
for name in ("engine.executor", "engine.gateway", "engine.risk",
             "engine.journal", "execution", "MetaTrader5"):
    assert name not in sys.modules, name
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
