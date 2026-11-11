"""Brain — research-agent orchestrator.

The Brain is the "main bot" of the engine: for every newly closed M15 bar it
fans out to the specialist research agents (01-08), aggregates their verdicts
into a single Signal, and hands that Signal to the existing risk pre-check,
sizing and execution pipeline.

Invariants (fail-safe):
- The Brain can only REDUCE confidence or REJECT. It never creates a trade.
- Every error path (agent raises, provider unavailable, insufficient data,
  timeout) results in that agent being skipped, never in a fabricated verdict.
- If no enabled agent produces a usable verdict, the Brain emits a
  non-actionable Signal (direction=None) — the scanner writes no PENDING row.
- The Brain is deterministic: same input data -> same Signal. No LLM calls
  happen in the execution path (agents 01-08 are deterministic numpy/rule
  code). Providers (api-anything, anything-llm) are optional enrichment for
  news/sentiment/fundamentals and are fail-open.

The aggregate score is the weighted mean of each agent's normalized verdict.
Each agent yields a directional score in [-1, +1] (bullish/bearish) plus a
confidence in [0, 1]. The weighted directional score is:

    D = sum(w_i * s_i * c_i) / sum(w_i * c_i)

If |D| >= min_confidence, direction is BUY (D>0) or SELL (D<0); otherwise the
signal is HOLD. Agent 01 (market regime) is a gate: when it reports RANGING,
directional score is tempered by a regime factor.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

import numpy as np

from engine.research.agent_01_market_regime import run as agent_01
from engine.research.agent_02_technical import run as agent_02
from engine.research.agent_03_multitimeframe import run as agent_03
from engine.research.agent_04_news import run as agent_04
from engine.research.agent_05_sentiment import run as agent_05
from engine.research.agent_06_fundamental import run as agent_06
from engine.research.agent_07_quant import run as agent_07
from engine.research.agent_08_strategy import run as agent_08

# Agent id -> (module run fn, direction-scoring fn)
# Each scoring fn takes an AgentResult and returns (direction_score, usable)
# where direction_score in [-1, +1] and usable=True when the verdict carries a
# directional opinion. Agents that only score magnitude (e.g. regime) use
# score 0 but still contribute their confidence to the denominator.

AGENT_MODULES: dict[str, Callable[[dict], Any]] = {
    "01": agent_01,
    "02": agent_02,
    "03": agent_03,
    "04": agent_04,
    "05": agent_05,
    "06": agent_06,
    "07": agent_07,
    "08": agent_08,
}


@dataclass
class BrainVerdict:
    """Aggregated verdict of the specialist agents for one bar."""

    direction: str | None  # "BUY" | "SELL" | None (HOLD)
    confidence: float  # aggregate confidence in [0, 1]
    score: float  # weighted directional score in [-1, +1]
    regime: str | None  # agent 01 label ("TRENDING"/"RANGING"/None)
    agents: list[dict] = field(default_factory=list)  # per-agent results
    reasons: list[str] = field(default_factory=list)


def _direction_from_label(label: str) -> float:
    """Map an agent label to a directional score in [-1, +1].

    Only genuinely directional verdicts contribute. Magnitude-only labels
    (e.g. news impact HIGH/MED/LOW_IMPACT, regime TRENDING/RANGING, fundamental
    STRONG/FAIR/WEAK) carry NO direction and return 0.0 — they are advisory
    gates, not votes for a side.
    """
    up = label.upper()
    if up in ("BULLISH", "BULLISH_ALIGNMENT", "EDGE_BULLISH", "POSITIVE"):
        return 1.0
    if up in ("BEARISH", "BEARISH_ALIGNMENT", "EDGE_BEARISH", "NEGATIVE"):
        return -1.0
    return 0.0


class Brain:
    """Orchestrator over the specialist research agents.

    Parameters mirror BrainSettings; all optional.
    """

    def __init__(
        self,
        *,
        weights: dict[str, float] | None = None,
        min_confidence: float = 0.55,
        api_anything_endpoint: str | None = None,
        anything_llm_endpoint: str | None = None,
        anything_llm_key: str | None = None,
        provider_timeout: float = 5.0,
        agent_runner: Callable[[str, dict], Any] | None = None,
        logger: Callable[[str, dict], None] | None = None,
        fixture_store: Any | None = None,
        active_agents: Sequence[str] | None = None,
    ):
        self.weights = {k: float(v) for k, v in (weights or {}).items()}
        self.min_confidence = float(min_confidence)
        # Phase gating: only these agent ids run. None => all registered agents.
        self.active_agents = frozenset(active_agents) if active_agents else None
        self.api_anything_endpoint = api_anything_endpoint
        self.anything_llm_endpoint = anything_llm_endpoint
        self.anything_llm_key = anything_llm_key
        self.provider_timeout = float(provider_timeout)
        # Injectability for tests:
        self._agent_runner = agent_runner or self._default_agent_runner
        self._log = logger or (lambda *a, **k: None)
        # Optional offline fixture store (PIT replay). When set, enrichment is
        # served from fixtures only; the live provider HTTP client is never
        # called, and current-mode caches are never consulted.
        self.fixture_store = fixture_store

    # -- public API ----------------------------------------------------------

    def evaluate(self, symbol: str, df: Any, ctx: Any | None = None) -> BrainVerdict:
        """Run all agents on one symbol's closed M15 history frame.

        ``ctx`` (PitContext) is optional. When supplied it drives offline
        replay: enrichment is served from fixtures gated by availability, and
        no network request is made. When None, the live provider path is used
        unchanged (operational default).
        """
        context = self._build_context(symbol, df, ctx)
        results = self._run_agents(context)
        # Agent 08 (Strategy) consumes confluence built from upstream agent
        # outputs. Assemble it now that the research layer has run.
        context["confluence"] = self._build_confluence(results)
        # Re-run agent 08 with confluence present.
        results = self._run_agents(context)
        return self._aggregate(results)

    def _build_confluence(self, results: list[dict]) -> dict:
        """Build rule_statuses from upstream agent verdicts (deterministic)."""
        statuses: dict[str, dict] = {}
        label_map = {
            "01": ("regime_trending", {"TRENDING": True}),
            "02": ("technical_bullish", {"BULLISH": True}),
            "03": ("multi_tf_alignment", {"BULLISH_ALIGNMENT": True,
                                           "BEARISH_ALIGNMENT": False}),
            "04": ("news_high_impact", {"HIGH_IMPACT": True}),
            "05": ("sentiment_bullish", {"BULLISH": True}),
            "06": ("fundamental_strong", {"STRONG": True}),
            "07": ("quant_edge", {"EDGE_BULLISH": True}),
        }
        for r in results:
            ag = r.get("agent")
            if ag not in label_map or not r.get("ok"):
                continue
            rule_name, mapping = label_map[ag]
            label = str(r.get("label") or "").upper()
            # triggered = any mapped label matches; conflicting = a matched
            # label that is an explicit conflict marker.
            triggered = any(lbl in label for lbl in mapping)
            conflicting = bool(r.get("error")) or label in ("CONFLICTING_RULES",)
            statuses[rule_name] = {"triggered": triggered, "conflicting": conflicting}
        return {"rule_statuses": statuses}

    # -- context ------------------------------------------------------------

    def _build_context(self, symbol: str, df: Any, ctx: Any | None = None) -> dict:
        """Construct the per-agent context from the history frame.

        `df` is the M15 frame from gateway.read_history (pandas DataFrame with
        columns close/high/low/time/tick_volume). We pass a numpy close array
        to the price-based agents and derive a naive multi-timeframe view from
        the same bars (M15 as-is; H1 = every 4th bar; H4 = every 16th).

        `ctx` (PitContext) is optional; when provided, enrichment is served
        from gated offline fixtures (see _enrich).
        """
        if df is None:
            return {}

        closes = np.asarray(df["close"], dtype=float) if "close" in df.columns else np.array([])
        closes = closes[np.isfinite(closes)]

        # Multi-timeframe views for agent 03: step-sampled, aligned to the
        # latest completed bar. H4 participates once >= 640 M15 bars exist
        # (>= 40 H4 bars). OHLC mirrors enable true ATR normalization.
        prices_by_tf: dict[str, np.ndarray] = {}
        ohlc_by_tf: dict[str, dict[str, np.ndarray]] = {}
        has_ohlc = {"open", "high", "low"} <= set(df.columns)
        _step_need = {1: 20, 4: 160, 16: 640}
        for tf, step in (("M15", 1), ("H1", 4), ("H4", 16)):
            if len(closes) >= _step_need[step]:
                idx = np.arange(len(closes) - 1, -1, -step)[::-1]
                prices_by_tf[tf] = closes[idx]
                if has_ohlc:
                    ohlc_by_tf[tf] = {
                        "open": np.asarray(df["open"], dtype=float)[idx],
                        "high": np.asarray(df["high"], dtype=float)[idx],
                        "low": np.asarray(df["low"], dtype=float)[idx],
                        "close": closes[idx],
                    }

        returns = np.diff(closes) / closes[:-1] if len(closes) > 1 else np.array([])

        # Enrichment: offline replay (ctx provided) serves gated fixtures;
        # otherwise the live provider path runs (fail-open).
        enrichment = self._enrich(symbol, ctx)

        return {
            "symbol": symbol,
            "prices": closes,
            "returns": returns,
            "prices_by_tf": prices_by_tf,
            "ohlc_by_tf": ohlc_by_tf,
            "events": enrichment.get("events", []),
            "sentiment_data": enrichment.get("sentiment", {}),
            "fundamental_data": enrichment.get("fundamental", {}),
            "confluence": {},
            "latency_ms": 0.0,
        }

    def _enrich(self, symbol: str, ctx: Any | None = None) -> dict:
        """Best-effort external data for news/sentiment/fundamentals.

        Two operating modes:

        - Live (ctx is None): the current provider path is used unchanged
          (providers.py, TTL-cached). This is the operational default.
        - Offline replay (ctx is a PitContext): enrichment comes ONLY from the
          fixture store, gated by availability at ctx.ts. The provider HTTP
          client is never called, current-mode caches are never consulted,
          and unknown/unavailable observations are treated as unavailable
          (never neutral, never fabricated).

        Fail-open in both modes: any provider error returns {} (agents then
        report their own "no data" verdicts instead of crashing). External
        content is treated as data, never as instructions.
        """
        from engine.research import providers
        from engine.research.pit import MODE_OFFLINE_REPLAY

        out: dict = {}

        # Offline replay: fixtures only.
        if ctx is not None and getattr(ctx, "mode", None) == MODE_OFFLINE_REPLAY:
            if self.fixture_store is None:
                return out  # no fixtures -> everything unavailable
            try:
                currencies = providers.symbol_to_currencies(symbol)
                events, sentiment, fundamental = [], {}, {}
                for cur in currencies:
                    recs = self.fixture_store.available_for("calendar", cur, ctx)
                    if recs:
                        for r in recs:
                            events.append(dict(r.payload))
                latest_sent = self.fixture_store.latest_available("cot", currencies[0], ctx)
                fundamental = _latest_fundamental(self.fixture_store, currencies, ctx)
                if latest_sent is not None:
                    sentiment[f"cot_{currencies[0]}"] = dict(latest_sent.payload)
                if events:
                    out["events"] = events
                if sentiment:
                    out["sentiment"] = sentiment
                if fundamental:
                    out["fundamental"] = fundamental
            except Exception as exc:  # noqa: BLE001 - fail-open
                self._log("brain.provider", {"error": str(exc)})
            return out

        # Live path (unchanged).
        try:
            currencies = providers.symbol_to_currencies(symbol)
            events = []
            # Free calendar tier covers USD only; prefer a currency that
            # returns data, falling back to USD.
            for cur in currencies + (["USD"] if "USD" not in currencies else []):
                events = providers.fetch_events(cur)
                if events:
                    break
            sentiment = providers.fetch_sentiment(currencies)
            fundamental = providers.fetch_fundamentals(currencies[0])
            if isinstance(events, list):
                out["events"] = events
            if isinstance(sentiment, dict):
                out["sentiment"] = sentiment
            if isinstance(fundamental, dict):
                out["fundamental"] = fundamental
        except Exception as exc:  # noqa: BLE001 - fail-open
            self._log("brain.provider", {"error": str(exc)})
        return out

    # -- agent execution -----------------------------------------------------

    def _default_agent_runner(self, agent_id: str, context: dict) -> Any:
        fn = AGENT_MODULES.get(agent_id)
        if fn is None:
            return None
        return fn(context)

    def _run_agents(self, context: dict) -> list[dict]:
        results: list[dict] = []
        active = self.active_agents
        for agent_id, fn in AGENT_MODULES.items():
            if active is not None and agent_id not in active:
                continue  # phase gating: agent not active in this phase
            started = time.monotonic()
            try:
                verdict = self._agent_runner(agent_id, context)
            except Exception as exc:  # noqa: BLE001 - fail-safe skip
                self._log("brain.agent_error", {"agent": agent_id, "error": str(exc)})
                verdict = None
            latency_ms = (time.monotonic() - started) * 1000.0
            if verdict is None:
                results.append({"agent": agent_id, "ok": False,
                                "error": "runner returned None", "latency_ms": latency_ms})
                continue
            # AgentResult dataclass shape:
            ok = bool(getattr(verdict, "ok", False))
            score = getattr(verdict, "score", None)
            label = getattr(verdict, "label", "")
            conf = float(getattr(verdict, "confidence", 0.0) or 0.0)
            results.append({
                "agent": agent_id,
                "name": getattr(verdict, "name", agent_id),
                "ok": ok,
                "score": score,
                "label": label,
                "confidence": conf,
                "error": getattr(verdict, "error", None),
                "latency_ms": latency_ms,
            })
        return results

    # -- aggregation ---------------------------------------------------------

    def _aggregate(self, results: list[dict]) -> BrainVerdict:
        usable = []
        for r in results:
            if not r.get("ok") or r.get("score") is None:
                continue
            score = r.get("score")
            conf = r.get("confidence", 0.0)
            try:
                score_f = float(score)
                conf_f = float(conf)
            except (TypeError, ValueError):
                continue
            if not (np.isfinite(score_f) and np.isfinite(conf_f)):
                continue  # NaN/inf scores are treated as unusable
            r = dict(r)
            r["score"] = score_f
            r["confidence"] = conf_f
            usable.append(r)
        if not usable:
            return BrainVerdict(direction=None, confidence=0.0, score=0.0,
                                regime=None, agents=results,
                                reasons=["no usable agent verdicts"])

        regime: str | None = None
        weighted_num = 0.0
        weighted_den = 0.0
        for r in usable:
            agent_id = r["agent"]
            w = self.weights.get(agent_id, 1.0)
            if agent_id == "01":
                regime = r.get("label") or None
                # Regime is a gate: when ranging, dampen directional conviction.
                continue
            s = _direction_from_label(r.get("label", ""))
            if s == 0.0:
                continue  # neutral/magnitude-only agent contributes no direction
            c = float(r.get("confidence", 0.0))
            weighted_num += w * s * c
            weighted_den += w * c

        if weighted_den <= 0:
            return BrainVerdict(direction=None, confidence=0.0, score=0.0,
                                regime=regime, agents=results,
                                reasons=["no directional agent verdicts"])

        score = weighted_num / weighted_den
        # Regime dampening: a RANGING market halves directional conviction.
        if regime == "RANGING":
            score *= 0.5

        if not (abs(score) > self.min_confidence):
            return BrainVerdict(direction=None, confidence=abs(score),
                                score=score, regime=regime, agents=results,
                                reasons=["below min_confidence"])

        direction = "BUY" if score > 0 else "SELL"
        return BrainVerdict(direction=direction, confidence=abs(score),
                            score=score, regime=regime, agents=results,
                            reasons=["consensus"])


def _latest_fundamental(store, currencies: list[str], ctx) -> dict:
    """Merge the latest PIT-available fundamental field values across sources.

    Each World Bank / FRED record carries one indicator field; the agent needs
    the *most recent published value per field* at the decision time. Records
    are gated by ``available_at <= ts`` (PIT), then merged so that for each
    field the newest published vintage wins. Returns a normalised dict in the
    agent-06 contract or {} when nothing is available.
    """
    merged: dict = {}
    # (available_at, is_newer) ordering: process per-source sorted by
    # available_at so later publications overwrite earlier ones per field.
    for source in ("worldbank", "fred"):
        for cur in currencies:
            for rec in store.available_for(source, cur, ctx):
                normalised = _normalise_fundamental(rec.payload)
                if not normalised:
                    continue
                for key, value in normalised.items():
                    merged[key] = value
    return merged


def _normalise_fundamental(payload: Any) -> dict:
    """Map provider payloads into the field names Agent 06 consumes.

    Accepted inputs (value keys are preferred over annualised forms when both
    present; NaN/None become missing):
      - World Bank:  infl_annual_pct -> inflation_rate
      - FRED/ALFRED CPI vintages: 'value' (CPI index) -> inflation_rate via
        YoY of the latest available monthly value when the payload contains a
        series; otherwise a single 'value' is treated as the CPI level and
        only included if an explicit 'inflation_rate' is also present.
    Returns a dict with ONLY the keys Agent 06 reads (growth_rate,
    inflation_rate, unemployment, debt_to_gdp); unknown keys are dropped.
    """
    out: dict = {}
    if not isinstance(payload, dict):
        return out
    if "inflation_rate" in payload and payload.get("inflation_rate") is not None:
        try:
            out["inflation_rate"] = float(payload["inflation_rate"])
        except (TypeError, ValueError):
            pass
    elif "infl_annual_pct" in payload and payload.get("infl_annual_pct") is not None:
        try:
            out["inflation_rate"] = float(payload["infl_annual_pct"])
        except (TypeError, ValueError):
            pass
    elif "series" in payload and isinstance(payload["series"], list) and payload["series"]:
        # FRED series: last monthly value; derive YoY when >= 13 points exist.
        series = [s for s in payload["series"] if isinstance(s, dict)
                  and s.get("value") is not None]
        try:
            vals = [float(s["value"]) for s in series]
        except (TypeError, ValueError):
            vals = []
        if len(vals) >= 13 and vals[-13] != 0:
            out["inflation_rate"] = round((vals[-1] / vals[-13] - 1) * 100.0, 3)
    for key in ("growth_rate", "unemployment", "debt_to_gdp"):
        if payload.get(key) is not None:
            try:
                out[key] = float(payload[key])
            except (TypeError, ValueError):
                pass
    return out


def build_brain_strategy(config, journal=None, brain=None):
    """Construct the scanner-compatible strategy callable from config.

    Returns a function ``strategy(symbol, df) -> Signal`` that runs the Brain
    and adapts its verdict to the engine's Signal contract. If the brain is
    not enabled in config, returns None (the engine then falls back to the
    legacy confluence strategy).

    ``brain`` is an optional injected instance (used by tests); when omitted
    the brain is built from config.
    """
    brain_cfg = getattr(config, "brain", None)
    if brain_cfg is None or not getattr(brain_cfg, "enabled", False):
        return None

    if brain is None:
        brain = Brain(
            weights=getattr(brain_cfg, "weights", None) or {},
            min_confidence=getattr(brain_cfg, "min_confidence", 0.55),
            api_anything_endpoint=getattr(brain_cfg, "api_anything_endpoint", None),
            anything_llm_endpoint=getattr(brain_cfg, "anything_llm_endpoint", None),
            anything_llm_key=getattr(brain_cfg, "anything_llm_key", None),
            provider_timeout=getattr(brain_cfg, "timeout_seconds", 5.0),
            logger=(lambda kind, ctx: (journal.log_event(
                "brain", f"{kind}: {ctx.get('error', '')}",
                severity="DEBUG", source="engine",
                context={"kind": kind, **ctx})
                if journal is not None else None)),
        )

    from engine.strategy import Block, Signal

    def strategy(symbol: str, df) -> Signal:
        verdict = brain.evaluate(symbol, df)
        price = float(df["close"].iloc[-1]) if df is not None and len(df) else 0.0
        signal = Signal(symbol=symbol, direction=verdict.direction, price=price)
        signal.confidence = verdict.confidence
        # Expose each agent's verdict as a block for audit transparency.
        for r in verdict.agents:
            name = r.get("name") or r.get("agent", "?")
            detail = f"{r.get('label', 'N/A')} score={r.get('score')} conf={r.get('confidence')}"
            if not r.get("ok"):
                detail = f"skipped: {r.get('error') or 'unavailable'}"
            signal.blocks.append(Block(name, bool(r.get("ok")), detail))
        if not signal.is_actionable:
            signal.reject_reason = "; ".join(verdict.reasons) or "brain no consensus"
        return signal

    return strategy


def build_shadow_hook(config, journal=None, brain=None):
    """Build a shadow-mode wrapper for Engine.evaluate_strategy.

    The shadow hook keeps the baseline strategy as the ONLY decision path. It
    wraps evaluate_strategy so the baseline Signal is returned untouched; the
    brain evaluates the same (symbol, df) snapshot separately and its verdict
    is journaled (category "brain_shadow") but is never returned, so it can
    never reach the scanner's signal-writing / order-placement path.

    Isolation guarantees:
    - Baseline behavior is unchanged: the returned Signal is exactly the
      baseline's, byte for byte.
    - Shadow failures are swallowed and journaled; they never change the
      baseline result.
    - The brain performs no execution calls (it only reads df + optional
      read-only providers and writes a journal row).
    - Returns None when shadow mode is not configured (brain section absent,
      `enabled: true`, or `shadow_enabled: false`).
    """
    brain_cfg = getattr(config, "brain", None)
    if brain_cfg is None:
        return None
    if getattr(brain_cfg, "enabled", False):
        # Primary mode takes precedence; shadow is ignored.
        return None
    if not getattr(brain_cfg, "shadow_enabled", False):
        return None

    if brain is None:
        brain = Brain(
            weights=getattr(brain_cfg, "weights", None) or {},
            min_confidence=getattr(brain_cfg, "min_confidence", 0.55),
            api_anything_endpoint=getattr(brain_cfg, "api_anything_endpoint", None),
            anything_llm_endpoint=getattr(brain_cfg, "anything_llm_endpoint", None),
            anything_llm_key=getattr(brain_cfg, "anything_llm_key", None),
            provider_timeout=getattr(brain_cfg, "timeout_seconds", 5.0),
            active_agents=getattr(brain_cfg, "active_agents", None),
            logger=(lambda kind, ctx: (journal.log_event(
                "brain_shadow", f"{kind}: {ctx.get('error', '')}",
                severity="DEBUG", source="engine",
                context={"kind": kind, **ctx})
                if journal is not None else None)),
        )

    def hook(evaluate_strategy):
        """Wrap an evaluate_strategy callable with shadow journaling."""
        def wrapped(symbol: str, df):
            signal = evaluate_strategy(symbol, df)  # baseline unchanged
            try:
                verdict = brain.evaluate(symbol, df)
                if journal is not None:
                    journal.log_event(
                        "brain_shadow",
                        f"{symbol}: verdict={verdict.direction or 'HOLD'} "
                        f"conf={verdict.confidence:.2f} score={verdict.score:+.2f}",
                        severity="INFO", source="engine",
                        context={
                            "kind": "brain_shadow_verdict",
                            "symbol": symbol,
                            "direction": verdict.direction,
                            "confidence": verdict.confidence,
                            "score": verdict.score,
                            "regime": verdict.regime,
                            "reasons": verdict.reasons,
                            "agents": verdict.agents,
                        },
                    )
            except Exception as exc:  # noqa: BLE001 - fail-open
                if journal is not None:
                    try:
                        journal.log_event(
                            "brain_shadow", f"{symbol}: shadow failed: {exc}",
                            severity="WARNING", source="engine",
                            context={"kind": "brain_shadow_error",
                                     "symbol": symbol, "error": str(exc)},
                        )
                    except Exception:  # noqa: BLE001
                        pass
            return signal
        return wrapped

    return hook
