"""Point-in-time (PIT) data & look-ahead audit harness.

Goal
----
Give the engine a way to prove that historical/offline evaluation only uses
information demonstrably available *at* the decision timestamp, and to detect
look-ahead contamination in the strategy/brain pipeline.

What this module defines
------------------------
1. ``PitContext`` — explicit evaluation context:
   - decision timestamp (``ts``), in UTC
   - mode (``offline_replay`` | ``current_collection``)
   - source/data version, observation/event period, publication/available-at
     time, retrieval time, revision/vintage
2. ``Observation`` — an external datum with an explicit ``available_at``
   (UTC). This is the *publication/available-at* time, not the event time.
3. ``is_available_at(obs, ctx)`` — the core availability rule. A datum is
   usable at the decision timestamp only if ``available_at <= ts``. Unknown
   availability (``available_at is None``) ⇒ NOT available for historical
   evaluation (fail closed).
4. ``namespace_cache_key(...)`` — cache keys must be namespaced by provider,
   request, *evaluation mode*, and data vintage. A TTL alone is not PIT
   protection: a populated current-data cache must never leak into offline
   replay.
5. ``PitHarness`` — exercises the existing Brain (or a supplied evaluator)
   under the above rules. It can inject future observations, alter data,
   and compare verdicts.

Important scope notes
---------------------
- This harness is an audit/testing tool. It does not change engine behavior.
- It does NOT prove universal absence of look-ahead; it detects specific
  contamination classes and is validated with positive controls (planted
  bugs) and causal controls.
- No network calls, no broker connection, no engine mode changes. All
  providers are injected as fixtures.

Design influences (documented, not copied)
-----------------------------------------
- Reference architectures studied for the *concepts* (no code taken):
  - freqtrade: signal shifting / DataProvider slicing to current candle, and
    the LookaheadAnalysis audit idea.
  - NexusTradingForexBot: explicit completed-vs-forming bar handling and
    provider-health envelope (GOOD/DEGRADED/INVALID) fail-closed gating.
  - nofx: closed-bar-only decisions and timestamp normalization.
  These inspired the *behavioral spec* here; this code is written fresh for
  this project and does not guarantee absence of license obligations simply
  because it is newly written.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Evaluation context
# ---------------------------------------------------------------------------

MODE_OFFLINE_REPLAY = "offline_replay"
MODE_CURRENT_COLLECTION = "current_collection"


@dataclass(frozen=True)
class PitContext:
    """Everything needed to decide whether a datum may be used at time T."""

    ts: datetime  # decision timestamp (UTC)
    mode: str = MODE_OFFLINE_REPLAY
    source_version: str | None = None
    #: The period the data describes (e.g. "2026-Q3") vs when it became known.
    observation_period: str | None = None
    publication_at: datetime | None = None  # when the value was released
    retrieval_at: datetime | None = None  # when we fetched it
    vintage: str | None = None  # revision label if known

    def __post_init__(self):
        if self.ts.tzinfo is None:
            object.__setattr__(self, "ts", self.ts.replace(tzinfo=timezone.utc))


@dataclass(frozen=True)
class Observation:
    """An external datum with an explicit available-at time (UTC)."""

    id: str
    value: Any
    available_at: datetime | None  # None => availability unknown
    #: The *event/observation* time (e.g. calendar event time, COT report
    #: date, World Bank observation year). NOT the same as available_at.
    event_time: datetime | None = None
    retrieval_at: datetime | None = None
    vintage: str | None = None


def is_available_at(obs: Observation, ctx: PitContext) -> bool:
    """Core availability rule.

    A datum is usable at decision time ``ctx.ts`` only if its available-at
    time is known and <= the decision time. Unknown availability → not
    available (fail closed). This deliberately distinguishes:
    - calendar event time ≠ publication time (a scheduled event may be known
      before it occurs, but its result is not known before release)
    - COT report date ≠ publication date
    - World Bank observation year ≠ when the value became available
    """
    if ctx.mode == MODE_CURRENT_COLLECTION:
        # Live collection: current data is the point of truth (still not
        # injecting *future* data — see ts comparison below).
        if obs.available_at is not None and obs.available_at > ctx.ts:
            return False
        return True
    # Offline replay: strict PIT.
    if obs.available_at is None:
        return False
    return obs.available_at <= ctx.ts


def filter_available(obs_list: list[Observation], ctx: PitContext) -> list[Observation]:
    return [o for o in obs_list if is_available_at(o, ctx)]


def namespace_cache_key(
    provider: str,
    request: str,
    *,
    mode: str = MODE_OFFLINE_REPLAY,
    vintage: str | None = None,
) -> str:
    """Cache namespace: provider + request + evaluation mode + vintage.

    A TTL-only cache is not PIT-safe: the same provider+request key must not
    serve a current-data entry to an offline replay. Mode (and vintage, when
    known) are part of the key so cold/populated caches never cross.
    """
    parts = [mode, provider, request]
    if vintage:
        parts.append(vintage)
    return ":".join(parts)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def hash_payload(payload: dict) -> str:
    """Deterministic content hash for fixtures/config reproducibility."""
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------

@dataclass
class VerdictProbe:
    """Machine-readable snapshot of one evaluation at a decision time."""

    ts: datetime
    direction: str | None
    score: float
    confidence: float
    regime: str | None
    agent_ok: dict[str, bool]
    reasons: list[str] = field(default_factory=list)
    # Full per-agent rows (label/score/confidence) for diagnostic deltas.
    agents_raw: list[dict] = field(default_factory=list)


class PitHarness:
    """Exercise an evaluator under PIT rules and compare verdicts.

    The evaluator is a callable ``evaluator(symbol, df, context) -> verdict
    dict`` (default wraps Brain.evaluate). Providers are injected fixtures —
    the harness never calls the network.
    """

    def __init__(
        self,
        evaluator: Callable[[str, Any, int, PitContext], Any] | None = None,
        *,
        symbol: str = "EURUSD",
        window: int = 300,
    ):
        self.evaluator = evaluator or self._default_evaluator
        self.symbol = symbol
        self.window = window

    # -- default evaluator (uses the engine Brain) --------------------------

    def _default_evaluator(self, symbol: str, df, at: int, ctx: PitContext) -> Any:
        from engine.research.brain import Brain

        # Evaluate at decision index `at` using only bars up to and including
        # it (PIT discipline). A caller-supplied evaluator may choose to
        # ignore this and leak future bars — that is what the auditor detects.
        brain = Brain(min_confidence=0.55)
        prefix = df.iloc[: at + 1].reset_index(drop=True)
        return brain.evaluate(symbol, prefix)

    # -- probe helpers ------------------------------------------------------

    def probe(
        self,
        df,
        ctx: PitContext,
        *,
        at_index: int | None = None,
    ) -> VerdictProbe:
        """Evaluate the decision at ``at_index`` using only the passed df.

        ``at_index`` defaults to the last index of ``df`` (decision at the
        final available bar). Callers comparing a fixed decision point pass
        the same ``at_index`` with different df lengths (prefix vs extended).
        """
        at = len(df) - 1 if at_index is None else at_index
        verdict = self.evaluator(self.symbol, df, at, ctx)
        return self._probe_from_verdict(verdict, ctx.ts)

    @staticmethod
    def _probe_from_verdict(verdict, ts: datetime) -> VerdictProbe:
        direction = getattr(verdict, "direction", None)
        score = float(getattr(verdict, "score", 0.0) or 0.0)
        confidence = float(getattr(verdict, "confidence", 0.0) or 0.0)
        regime = getattr(verdict, "regime", None)
        agent_ok = {}
        for a in getattr(verdict, "agents", []) or []:
            agent_ok[str(a.get("agent"))] = bool(a.get("ok"))
        reasons = list(getattr(verdict, "reasons", []) or [])
        agents_raw = []
        for a in getattr(verdict, "agents", []) or []:
            if isinstance(a, dict):
                agents_raw.append(dict(a))
        return VerdictProbe(
            ts=ts, direction=direction, score=score, confidence=confidence,
            regime=regime, agent_ok=agent_ok, reasons=reasons,
            agents_raw=agents_raw,
        )

    # -- comparisons --------------------------------------------------------

    @staticmethod
    def compare(a: VerdictProbe, b: VerdictProbe) -> dict:
        """Structural comparison of two verdict probes."""
        diffs = {}
        if a.direction != b.direction:
            diffs["direction"] = (a.direction, b.direction)
        if abs(a.score - b.score) > 1e-9:
            diffs["score"] = (a.score, b.score)
        if abs(a.confidence - b.confidence) > 1e-9:
            diffs["confidence"] = (a.confidence, b.confidence)
        if a.regime != b.regime:
            diffs["regime"] = (a.regime, b.regime)
        ok_a, ok_b = a.agent_ok, b.agent_ok
        agent_diffs = {k: (ok_a.get(k), ok_b.get(k))
                       for k in set(ok_a) | set(ok_b)
                       if ok_a.get(k) != ok_b.get(k)}
        if agent_diffs:
            diffs["agent_ok"] = agent_diffs
        return diffs

    # -- scenario helpers ---------------------------------------------------

    @staticmethod
    def prefix_through(df, idx: int, window: int):
        """Return the df prefix ending exactly at decision bar idx."""
        start = max(0, idx - window + 1)
        return df.iloc[start: idx + 1].reset_index(drop=True)

    @staticmethod
    def append_future(df, idx: int, future_bars: int):
        """Return df extended with future bars after idx."""
        return df.iloc[: idx + 1 + future_bars].reset_index(drop=True)

    def run_prefix_only(self, df, idx: int, ctx: PitContext) -> VerdictProbe:
        prefix = self.prefix_through(df, idx, self.window)
        # The decision bar is the final row of the prefix slice.
        return self.probe(prefix, ctx, at_index=len(prefix) - 1)

    def run_with_future(self, df, idx: int, ctx: PitContext,
                        future_bars: int = 30) -> VerdictProbe:
        ext = self.append_future(df, idx, future_bars)
        # Future window keeps original positions, so `idx` is the decision row.
        return self.probe(ext, ctx, at_index=idx)

    # -- leakage detection (heuristic, validated by positive controls) ------

    @staticmethod
    def classify_delta(diffs: dict) -> str:
        """Classify a comparison as leakage vs warm-up vs stateful.

        This is a *heuristic* classification used for audit reporting. It is
        NOT proof. It is validated by the positive/negative controls in the
        test suite (a harness that only passes existing code is insufficient).
        """
        if not diffs:
            return "identical"
        # Direction change or agent-availability change is the strongest
        # leakage signal.
        if "direction" in diffs:
            return "future_data_leak_candidate"
        if "agent_ok" in diffs:
            return "future_data_leak_candidate"
        # Score/confidence-only deltas may be warm-up/window effects, but a
        # large score flip is suspicious.
        if "score" in diffs and abs(diffs["score"][1] - diffs["score"][0]) > 0.9:
            return "future_data_leak_candidate"
        return "window_or_stateful_effect"
