import json

import pytest

from engine.research_protocol import (
    ProtocolError,
    bars_digest,
    brain_settings_digest,
    decode_request,
    decode_response,
)
from engine.worker.evaluation import evaluate_snapshot


def _wire(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def _request():
    bars = [{"time": 900, "open": 1.0, "high": 1.2, "low": 0.9,
             "close": 1.1, "tick_volume": 10}]
    settings = {"weights": {"02": 0.3}, "min_confidence": 0.7}
    return {
        "version": 2, "request_id": "r", "symbol": "EURUSD",
        "bar_open_utc": 900, "input_hash": bars_digest(bars), "bars": bars,
        "mode": "primary", "strategy_version": "1.0.0",
        "brain_settings": settings, "config_hash": brain_settings_digest(settings),
    }


def test_worker_uses_and_echoes_exact_settings(monkeypatch):
    from engine.worker import evaluation

    captured = {}
    real_brain = evaluation.Brain

    def build(**kwargs):
        captured.update(kwargs)
        return real_brain(**kwargs)

    monkeypatch.setattr(evaluation, "Brain", build)
    request = _request()
    result = decode_response(evaluate_snapshot(_wire(request)), request)
    assert captured == {"weights": {"02": 0.3}, "min_confidence": 0.7}
    assert result["config_hash"] == request["config_hash"]


def test_modified_settings_rejected():
    request = _request()
    request["brain_settings"]["weights"]["02"] = 0.9
    with pytest.raises(ProtocolError):
        decode_request(_wire(request))


@pytest.mark.parametrize("settings", [
    {"weights": {"09": 1}, "min_confidence": 0.5},
    {"weights": {"01": -1}, "min_confidence": 0.5},
    {"weights": {"01": True}, "min_confidence": 0.5},
    {"weights": {}, "min_confidence": 1.01},
    {"weights": {}, "min_confidence": True},
    {"weights": {}, "min_confidence": 0.5, "endpoint": "remote"},
    {"weights": {"01": 101}, "min_confidence": 0.5},
])
def test_invalid_settings_rejected(settings):
    request = _request()
    request["brain_settings"] = settings
    request["config_hash"] = brain_settings_digest(settings)
    with pytest.raises(ProtocolError):
        decode_request(_wire(request))


def test_response_wrong_config_hash_rejected():
    request = _request()
    response = json.loads(evaluate_snapshot(_wire(request)))
    response["config_hash"] = "0" * 64
    with pytest.raises(ProtocolError):
        decode_response(_wire(response), request)
