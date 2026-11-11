import json

import pytest

from engine.research_protocol import (
    ProtocolError,
    bars_digest,
    brain_settings_digest,
    decode_request,
    decode_response,
)


def _request():
    bars = [{"time": 900, "open": 1.0, "high": 1.2, "low": 0.9,
             "close": 1.1, "tick_volume": 10}]
    settings = {"weights": {}, "min_confidence": 0.55}
    return {"version": 2, "request_id": "request-1", "symbol": "EURUSD",
            "bar_open_utc": 900, "input_hash": bars_digest(bars), "bars": bars,
            "mode": "primary", "strategy_version": "1.0.0",
            "brain_settings": settings, "config_hash": brain_settings_digest(settings)}


def _response(request):
    return {key: request[key] for key in
            ("version", "request_id", "symbol", "bar_open_utc", "input_hash",
             "strategy_version", "config_hash")} | {
        "direction": "BUY", "confidence": 0.8, "reasons": [], "agents": []}


def _wire(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")


def test_valid_roundtrip():
    request = _request()
    assert decode_request(_wire(request)) == request
    response = _response(request)
    assert decode_response(_wire(response), request) == response


@pytest.mark.parametrize("field,value", [
    ("symbol", "GBPUSD"), ("bar_open_utc", 1800),
    ("request_id", "other"), ("input_hash", "0" * 64),
    ("strategy_version", "other"), ("version", 1), ("config_hash", "f" * 64),
])
def test_response_must_match_request(field, value):
    request = _request()
    response = _response(request)
    response[field] = value
    with pytest.raises(ProtocolError):
        decode_response(_wire(response), request)


@pytest.mark.parametrize("mutation", [
    pytest.param(b'{"version":1,"version":1}', id="duplicate"),
    pytest.param(b'{"value":NaN}', id="nan"),
    pytest.param(b"\xff", id="encoding"),
    pytest.param(b"x" * (1024 * 1024 + 1), id="oversize"),
])
def test_invalid_wire_is_rejected(mutation):
    with pytest.raises(ProtocolError):
        decode_request(mutation)


def test_request_cannot_supply_credentials_or_trade_authority():
    request = _request()
    request["approval"] = True
    with pytest.raises(ProtocolError):
        decode_request(_wire(request))


def test_request_rejects_modified_bars():
    request = _request()
    request["bars"][0]["close"] = 1.05
    with pytest.raises(ProtocolError):
        decode_request(_wire(request))


@pytest.mark.parametrize("confidence", [-1, 1.1, True])
def test_invalid_confidence_is_rejected(confidence):
    request = _request()
    response = _response(request)
    response["confidence"] = confidence
    with pytest.raises(ProtocolError):
        decode_response(_wire(response), request)


@pytest.mark.parametrize("change", [
    lambda r: r["bars"].append(dict(r["bars"][0])),
    lambda r: r["bars"][0].update(time=901),
    lambda r: r["bars"][0].update(high=0.8),
    lambda r: r["bars"][0].update(tick_volume=-1),
    lambda r: r.update(bars=[]),
    lambda r: r.update(mode="none"),
    lambda r: r.update(bar_open_utc=1800),
    lambda r: r["bars"][0].update(open=10**400),
])
def test_invalid_snapshot_is_rejected(change):
    request = _request()
    change(request)
    request["input_hash"] = bars_digest(request["bars"])
    with pytest.raises(ProtocolError):
        decode_request(_wire(request))


def test_huge_json_integer_is_rejected():
    with pytest.raises(ProtocolError):
        decode_request(b'{"version":' + b"9" * 5000 + b"}")


@pytest.mark.parametrize("extra", [
    {"order": {"symbol": "EURUSD", "volume": 1}},
    {"risk_approval": True},
    {"executable": "anything.exe"},
])
def test_response_rejects_non_advisory_fields(extra):
    request = _request()
    response = _response(request)
    response.update(extra)
    with pytest.raises(ProtocolError):
        decode_response(_wire(response), request)


@pytest.mark.parametrize("field,value", [
    ("direction", "ORDER"),
    ("reasons", ["x" * 65]),
    ("reasons", ["OK"] * 33),
    ("agents", [{"agent": "01", "label": "GOOD", "score": 0.1,
                 "confidence": 0.5, "extra": 1}]),
    ("agents", [{"agent": "01", "label": "GOOD", "score": 101,
                 "confidence": 0.5}]),
])
def test_invalid_response_audit_is_rejected(field, value):
    request = _request()
    response = _response(request)
    response[field] = value
    with pytest.raises(ProtocolError):
        decode_response(_wire(response), request)


def test_request_bar_count_limit():
    request = _request()
    request["bars"] = [dict(request["bars"][0], time=900 * (i + 1))
                       for i in range(701)]
    request["bar_open_utc"] = 900 * 701
    request["input_hash"] = bars_digest(request["bars"])
    with pytest.raises(ProtocolError):
        decode_request(_wire(request))


def test_nested_duplicate_fields_rejected():
    with pytest.raises(ProtocolError):
        decode_request(b'{"bars":[{"open":1,"open":2}]}')


def test_executable_serialization_rejected():
    with pytest.raises(ProtocolError):
        decode_request(b"\x80\x04N.")


@pytest.mark.parametrize("score", [-100, -50, 0, 0.75, 50, 100])
def test_agent_audit_preserves_bounded_native_scores(score):
    request = _request()
    response = _response(request)
    response["agents"] = [{"agent": "02", "label": "BULLISH",
                           "score": score, "confidence": 0.5}]
    assert decode_response(_wire(response), request) == response
