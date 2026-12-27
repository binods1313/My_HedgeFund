"""03 MultiTimeframeAgent - symmetric alignment across M15/H1/H4.

Redesigned (2026-11-10, approved proposal docs/agent03_redesign_proposal.md):

Primary trend strength: ATR-normalized MA separation
    strength = (fast_ma - slow_ma) / ATR14
Secondary confirmation: EMA slope, ATR-normalized
    slope = (EMA20[-1] - EMA20[-1 - SLOPE_WIN]) / ATR14
A timeframe votes BULLISH/BEARISH only when primary and confirmation agree in
sign and both exceed fixed thresholds. Alignment scoring is symmetric: both
bullish and bearish agreement are representable (BEARISH_ALIGNMENT is now
reachable). No ADX, no tuning, no optimization — all thresholds are fixed,
documented constants.

Deterministic: pure closed-bar prefix math; no randomness; no network.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

AGENT_ID = "03"
AGENT_NAME = "Multi-Timeframe Agent"
LAYER = "RESEARCH"

# -- fixed, documented parameters (NOT tuned) --------------------------------
MIN_TF_BARS = 40        # bars required for a timeframe to participate
ATR_PERIOD = 14
FAST_MA = 10
SLOW_MA = 50
EMA_SPAN = 20
SLOPE_WIN = 5
K_PRIMARY = 0.5         # |MA sep| / ATR threshold
K_CONFIRM = 0.25        # |EMA slope| / ATR threshold
ALIGN_GATE = 0.75       # dominance gate for an alignment label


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


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1)
    out = np.empty_like(values, dtype=float)
    if len(values) == 0:
        return out
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def _atr(high, low, close) -> float:
    """Mean TR over the last ATR_PERIOD closed bars (prefix only)."""
    h, l, c = np.asarray(high, dtype=float), np.asarray(low, dtype=float), np.asarray(close, dtype=float)
    n = len(c)
    if n < 2:
        return 0.0
    pc = c[:-1]
    tr = np.maximum.reduce([
        h[1:] - l[1:],
        np.abs(h[1:] - pc),
        np.abs(l[1:] - pc),
    ])
    m = min(ATR_PERIOD, len(tr))
    if m == 0:
        return 0.0
    return float(tr[-m:].mean())


def _vol_proxy(closes: np.ndarray) -> float:
    """Close-only fallback volatility when OHLC is not supplied."""
    if len(closes) < 3:
        return 0.0
    rets = np.diff(closes) / closes[:-1]
    m = min(ATR_PERIOD, len(rets))
    return float(np.std(rets[-m:]) * closes[-1])


def _trailing_sample_indices(n: int, step: int) -> np.ndarray:
    """Ascending indices ending at the last bar (step-sampled)."""
    if n <= 0:
        return np.array([], dtype=int)
    return np.arange(n - 1, -1, -step)[::-1]


def _analyze_tf(close: np.ndarray, high=None, low=None) -> dict:
    out = {"bars": len(close), "trend": "RANGING", "primary": 0.0,
           "confirm": 0.0, "atr": 0.0, "participates": False}
    if len(close) < MIN_TF_BARS:
        return out
    atr = _atr(high, low, close) if (high is not None and low is not None) else _vol_proxy(close)
    if atr <= 0 or not np.isfinite(atr):
        return out
    fast = float(np.mean(close[-FAST_MA:]))
    slow = float(np.mean(close[-SLOW_MA:]))
    primary = (fast - slow) / atr
    ema = _ema(close, EMA_SPAN)
    slope = (ema[-1] - ema[-1 - SLOPE_WIN]) / atr if len(ema) > SLOPE_WIN else 0.0
    same_sign = bool(np.sign(primary) == np.sign(slope)) and primary != 0.0
    strong = abs(primary) >= K_PRIMARY and abs(slope) >= K_CONFIRM
    out.update({"primary": round(float(primary), 4), "confirm": round(float(slope), 4),
                "atr": round(float(atr), 6), "participates": True})
    if same_sign and strong:
        out["trend"] = "BULLISH" if primary > 0 else "BEARISH"
    return out


def _summarise(tf_results: dict[str, dict]) -> tuple[str, float, float, int, int, bool]:
    bullish = sum(1 for r in tf_results.values() if r["trend"] == "BULLISH")
    bearish = sum(1 for r in tf_results.values() if r["trend"] == "BEARISH")
    participated = sum(1 for r in tf_results.values() if r["participates"])
    voted = bullish + bearish
    h4 = any(tf == "H4" and r["participates"] for tf, r in tf_results.items())
    if participated < 2:
        return "UNKNOWN", 0.0, 0.0, bullish, bearish, h4
    if voted == 0 or bullish == bearish:
        return "MIXED", 0.0, 0.0, bullish, bearish, h4
    dominant = max(bullish, bearish)
    dominance = dominant / voted
    score = dominance if bullish > bearish else -dominance
    label = ("BULLISH_ALIGNMENT" if bullish > bearish else "BEARISH_ALIGNMENT") \
        if dominance >= ALIGN_GATE else "MIXED"
    return label, score, dominance, bullish, bearish, h4


def run(context: dict[str, Any]) -> AgentResult:
    """Analyze symmetric alignment across timeframes.

    Context keys:
      prices_by_tf: {tf: closes ndarray} (required, backward compatible)
      ohlc_by_tf:  {tf: {open/high/low/close: ndarray}} (optional; enables
                    true ATR; otherwise a close-only volatility proxy is used)
    """
    try:
        prices_by_tf = context.get("prices_by_tf", {})
        ohlc_by_tf = context.get("ohlc_by_tf", {})
        if not prices_by_tf or len(prices_by_tf) < 2:
            return AgentResult(AGENT_ID, AGENT_NAME, LAYER, None, "UNKNOWN",
                               0.0, {}, False, "not enough timeframe data",
                               context.get("latency_ms", 0.0))

        tf_results: dict[str, dict] = {}
        for tf, closes in prices_by_tf.items():
            closes = np.asarray(closes, dtype=float)
            closes = closes[np.isfinite(closes)]
            ohlc = ohlc_by_tf.get(tf)
            high = low = None
            if ohlc:
                high = np.asarray(ohlc.get("high"), dtype=float)
                low = np.asarray(ohlc.get("low"), dtype=float)
            tf_results[tf] = _analyze_tf(closes, high, low)

        label, score, dominance, bullish, bearish, h4 = _summarise(tf_results)

        if label == "UNKNOWN":
            return AgentResult(AGENT_ID, AGENT_NAME, LAYER, None, "UNKNOWN",
                               0.0, {"timeframe_count": len(tf_results),
                                      "h4_participated": h4},
                               False, "not enough participating timeframes",
                               context.get("latency_ms", 0.0))

        features = {
            "timeframe_count": len(tf_results),
            "aligned_count": bullish + bearish,
            "bullish_count": bullish,
            "bearish_count": bearish,
            "dominance": round(dominance, 3),
            "h4_participated": h4,
            "signals": {tf: r["trend"] for tf, r in tf_results.items()},
            "score_details": {tf: {"primary": r["primary"], "confirm": r["confirm"],
                                   "atr": r["atr"], "participates": r["participates"]}
                              for tf, r in tf_results.items()},
        }
        return AgentResult(AGENT_ID, AGENT_NAME, LAYER, round(score, 3), label,
                           round(dominance, 2), features, True, None,
                           context.get("latency_ms", 0.0))
    except Exception as e:  # fail-open
        return AgentResult(AGENT_ID, AGENT_NAME, LAYER, None, "ERROR", 0.0,
                           {}, False, str(e), context.get("latency_ms", 0.0))
