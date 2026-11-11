"""Evaluate one validated market snapshot without external enrichment."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd

from engine.research.brain import Brain
from engine.research.pit import MODE_OFFLINE_REPLAY, PitContext
from engine.worker.protocol_validation import decode_request, decode_response

_REASONS = {
    "no usable agent verdicts": "NO_USABLE_AGENTS",
    "no directional agent verdicts": "NO_DIRECTIONAL_AGENTS",
    "below min_confidence": "BELOW_MIN_CONFIDENCE",
    "consensus": "CONSENSUS",
}


def evaluate_snapshot(data: bytes) -> bytes:
    request = decode_request(data)
    settings = request["brain_settings"]
    evaluator = Brain(weights=settings["weights"],
                      min_confidence=settings["min_confidence"])
    context = PitContext(
        ts=datetime.fromtimestamp(request["bar_open_utc"] + 900, timezone.utc),
        mode=MODE_OFFLINE_REPLAY,
    )
    verdict = evaluator.evaluate(
        request["symbol"], pd.DataFrame(request["bars"]), ctx=context
    )
    reasons = [_REASONS[reason] for reason in verdict.reasons]
    agents = [
        {"agent": result["agent"], "label": result["label"],
         "score": result["score"], "confidence": result["confidence"]}
        for result in verdict.agents if result["ok"] and result["score"] is not None
    ]
    if len(agents) != len(verdict.agents):
        reasons.append("AGENT_UNAVAILABLE")
    response = {
        key: request[key] for key in
        ("version", "request_id", "symbol", "bar_open_utc", "input_hash",
         "strategy_version", "config_hash")
    }
    response.update(
        direction=verdict.direction if verdict.direction is not None else "HOLD",
        confidence=verdict.confidence, reasons=reasons, agents=agents,
    )
    encoded = json.dumps(response, separators=(",", ":"), allow_nan=False).encode("utf-8")
    decode_response(encoded, request)
    return encoded
