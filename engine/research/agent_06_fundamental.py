"""06 FundamentalAgent - evaluates real historical macro data, coverage-aware.

Deprecated (2026-11-10): the previous contract defaulted missing fields to 0
("healthy"), which produced an optimistic STRONG label even with no data.
This version scores only the macro fields actually supplied (PIT-gated from
the World Bank / FRED fixture library) and reports coverage explicitly. No
data => N/A (fail-open), never an invented healthy score.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

AGENT_ID = "06"
AGENT_NAME = "Fundamental Agent"
LAYER = "RESEARCH"

# Component weights (each maps to a 0..25 sub-score; total scale = 100).
_FIELDS = ("growth_rate", "inflation_rate", "unemployment", "debt_to_gdp")


@dataclass(frozen=True)
class AgentResult:
    agent_id: str
    name: str
    layer: str
    score: float | None
    label: str
    confidence: float
    features: dict[str, Any]
    ok: bool
    error: str | None
    latency_ms: float


def _wrap_na(context, reason: str) -> AgentResult:
    return AgentResult(AGENT_ID, AGENT_NAME, LAYER, None, "N/A", 0.0,
                       {}, False, reason, context.get("latency_ms", 0.0))


def _component_score(field: str, value: float) -> float:
    """0..25 sub-score; healthy reference points per field."""
    if field == "growth_rate":
        return max(0.0, min(25.0, 25.0 + value * 5.0))
    if field == "inflation_rate":
        return max(0.0, min(25.0, 25.0 - value * 3.0))
    if field == "unemployment":
        return max(0.0, min(25.0, 25.0 - value * 2.0))
    if field == "debt_to_gdp":
        return max(0.0, min(25.0, 25.0 - value * 0.4))
    return 0.0


def run(context: dict[str, Any]) -> AgentResult:
    try:
        fundamental_data = context.get("fundamental_data", {})
        if not isinstance(fundamental_data, dict) or not fundamental_data:
            return _wrap_na(context, "no fundamental data")

        present: dict[str, float] = {}
        for field in _FIELDS:
            raw = fundamental_data.get(field)
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value == value:  # skip NaN
                present[field] = value

        if not present:
            return _wrap_na(context, "no usable fundamental metrics")

        components = {f: _component_score(f, v) for f, v in present.items()}
        total_score = round(sum(components.values()) / len(components) / 25.0 * 100.0, 1)
        coverage = len(present) / len(_FIELDS)

        if total_score >= 75:
            label = "STRONG"
        elif total_score >= 50:
            label = "FAIR"
        elif total_score > 0:
            label = "WEAK"
        else:
            label = "N/A"

        confidence = round(min(1.0, 0.5 + 0.125 * len(present)), 2)

        features = {
            "coverage": round(coverage, 2),
            "present_fields": sorted(present),
            "missing_fields": [f for f in _FIELDS if f not in present],
            "values": {f: round(v, 3) for f, v in present.items()},
            "score_components": {f: round(v, 2) for f, v in components.items()},
        }
        return AgentResult(AGENT_ID, AGENT_NAME, LAYER, total_score, label,
                           confidence, features, True, None,
                           context.get("latency_ms", 0.0))
    except Exception as e:
        return AgentResult(AGENT_ID, AGENT_NAME, LAYER, None, "ERROR", 0.0,
                           {}, False, str(e), context.get("latency_ms", 0.0))
