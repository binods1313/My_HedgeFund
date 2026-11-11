"""Strict, data-only research messages. This module does not transport them."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

MAX_MESSAGE_BYTES = 1024 * 1024
MAX_BARS = 700
MAX_REASONS = 32
MAX_AGENTS = 8
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_REQUEST_FIELDS = frozenset({
    "version", "request_id", "symbol", "bar_open_utc", "input_hash",
    "bars", "mode", "strategy_version", "brain_settings", "config_hash",
})
_RESPONSE_FIELDS = frozenset({
    "version", "request_id", "symbol", "bar_open_utc", "input_hash",
    "strategy_version", "config_hash", "direction", "confidence", "reasons", "agents",
})
_BAR_FIELDS = frozenset({"time", "open", "high", "low", "close", "tick_volume"})
_AGENT_FIELDS = frozenset({"agent", "label", "score", "confidence"})


class ProtocolError(ValueError):
    """Malformed or mismatched research data."""


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ProtocolError(f"invalid JSON number: {value}")


def _decode(data):
    if not isinstance(data, bytes) or len(data) > MAX_MESSAGE_BYTES:
        raise ProtocolError("invalid or oversized message")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=_invalid_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProtocolError("invalid JSON message") from exc
    if not isinstance(value, dict):
        raise ProtocolError("message must be an object")
    return value


def _fields(obj, expected):
    if not isinstance(obj, dict) or set(obj) != expected:
        raise ProtocolError("unexpected or missing fields")


def _number(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError("invalid number")
    try:
        finite = math.isfinite(value)
    except OverflowError as exc:
        raise ProtocolError("invalid number") from exc
    if not finite or (positive and value <= 0):
        raise ProtocolError("invalid number")
    return value


def _identity(message):
    if type(message["version"]) is not int or message["version"] != 2:
        raise ProtocolError("unsupported protocol version")
    for key in ("request_id", "symbol", "strategy_version"):
        if not isinstance(message[key], str) or not _IDENTIFIER.fullmatch(message[key]):
            raise ProtocolError(f"invalid {key}")
    bar_time = message["bar_open_utc"]
    if type(bar_time) is not int or bar_time < 0 or bar_time % 900:
        raise ProtocolError("invalid M15 bar timestamp")
    for key in ("input_hash", "config_hash"):
        if not isinstance(message[key], str) or not _HASH.fullmatch(message[key]):
            raise ProtocolError(f"invalid {key}")


def bars_digest(bars: list[dict[str, Any]]) -> str:
    try:
        encoded = json.dumps(bars, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode("ascii")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProtocolError("invalid bar data") from exc
    return hashlib.sha256(encoded).hexdigest()


def brain_settings_digest(settings: dict[str, Any]) -> str:
    try:
        encoded = json.dumps(settings, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode("ascii")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProtocolError("invalid brain settings") from exc
    return hashlib.sha256(encoded).hexdigest()


def _validate_settings(settings):
    _fields(settings, frozenset({"weights", "min_confidence"}))
    confidence = _number(settings["min_confidence"])
    if not 0 <= confidence <= 1:
        raise ProtocolError("invalid minimum confidence")
    weights = settings["weights"]
    if not isinstance(weights, dict) or not set(weights) <= {
        "01", "02", "03", "04", "05", "06", "07", "08"
    }:
        raise ProtocolError("invalid agent weights")
    for weight in weights.values():
        if not 0 <= _number(weight) <= 100:
            raise ProtocolError("invalid agent weight")


def decode_request(data: bytes) -> dict[str, Any]:
    request = _decode(data)
    _fields(request, _REQUEST_FIELDS)
    _identity(request)
    _validate_settings(request["brain_settings"])
    if brain_settings_digest(request["brain_settings"]) != request["config_hash"]:
        raise ProtocolError("brain configuration hash mismatch")
    if request["mode"] not in ("shadow", "primary"):
        raise ProtocolError("invalid mode")
    bars = request["bars"]
    if not isinstance(bars, list) or not 1 <= len(bars) <= MAX_BARS:
        raise ProtocolError("invalid bar count")
    previous = -1
    for bar in bars:
        _fields(bar, _BAR_FIELDS)
        stamp = bar["time"]
        if type(stamp) is not int or stamp <= previous or stamp % 900:
            raise ProtocolError("invalid bar ordering or timestamp")
        previous = stamp
        for key in ("open", "high", "low", "close"):
            _number(bar[key], positive=True)
        volume = _number(bar["tick_volume"])
        if (volume < 0 or bar["low"] > min(bar["open"], bar["close"])
                or bar["high"] < max(bar["open"], bar["close"])):
            raise ProtocolError("invalid bar values")
    if previous != request["bar_open_utc"] or bars_digest(bars) != request["input_hash"]:
        raise ProtocolError("bar timestamp or hash mismatch")
    return request


def decode_response(data: bytes, request: dict[str, Any]) -> dict[str, Any]:
    response = _decode(data)
    _fields(response, _RESPONSE_FIELDS)
    _identity(response)
    for key in ("version", "request_id", "symbol", "bar_open_utc",
                "input_hash", "strategy_version", "config_hash"):
        if response[key] != request[key] or type(response[key]) is not type(request[key]):
            raise ProtocolError(f"response {key} mismatch")
    if response["direction"] not in ("BUY", "SELL", "HOLD"):
        raise ProtocolError("invalid direction")
    if not 0 <= _number(response["confidence"]) <= 1:
        raise ProtocolError("invalid confidence")
    reasons = response["reasons"]
    if (not isinstance(reasons, list) or len(reasons) > MAX_REASONS
            or any(not isinstance(item, str) or not _IDENTIFIER.fullmatch(item) for item in reasons)):
        raise ProtocolError("invalid reasons")
    agents = response["agents"]
    if not isinstance(agents, list) or len(agents) > MAX_AGENTS:
        raise ProtocolError("invalid agents")
    seen = set()
    for agent in agents:
        _fields(agent, _AGENT_FIELDS)
        for key in ("agent", "label"):
            if not isinstance(agent[key], str) or not _IDENTIFIER.fullmatch(agent[key]):
                raise ProtocolError("invalid agent identifier or label")
        if agent["agent"] in seen:
            raise ProtocolError("duplicate agent")
        seen.add(agent["agent"])
        if not -100 <= _number(agent["score"]) <= 100 or not 0 <= _number(agent["confidence"]) <= 1:
            raise ProtocolError("invalid agent score or confidence")
    return response
