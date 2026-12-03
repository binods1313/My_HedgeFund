"""Gated second-opinion LLM crosscheck (Apinex) for trade setups.

Advisory only, non-authorizing, fail-open:

  - It NEVER authorizes a trade; it only surfaces an independent opinion.
  - Verdicts map to Gate-4 semantics: APPROVE -> PASS, REJECT -> REJECT
    (advisory), anything else / any error -> PASS (fail-open).
  - Gated behind ``llm_crosscheck.enabled`` (default False).
  - Hard cap on free-tier token consumption; when the cap is reached the
    crosscheck stops and reports SKIPPED (fail-open) rather than spending
    the free allowance.
  - Every invocation writes an audit record (category "llm_crosscheck")
    when a journal is supplied.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from engine.llm_providers import ApinexProvider

logger = logging.getLogger(__name__)

#: Free-tier one-time allowance is 10M tokens; default cap is conservative.
DEFAULT_MAX_TOTAL_TOKENS = 500_000
DEFAULT_MODEL = "free/deepseek-v4.1-flash"

# Process-local free-tier token budget (reset per engine start).
_FREE_TOKENS_USED = 0


@dataclass(frozen=True)
class CrosscheckResult:
    verdict: str                # PASS | REDUCE_CONFIDENCE | REJECT | SKIPPED
    reason: str
    model: str
    source: str = "apinex"
    capped: bool = False
    raw_verdict: str = ""


def reset_token_budget() -> None:
    """Reset the process-local free-tier token counter (tests)."""
    global _FREE_TOKENS_USED
    _FREE_TOKENS_USED = 0


def _map_verdict(raw: str) -> tuple[str, str]:
    """Map an Apinex verdict to Gate-4 semantics (advisory)."""
    upper = (raw or "").strip().upper()
    if upper in {"APPROVE", "APPROVED", "YES", "OK", "PASS"}:
        return "PASS", "second opinion approves the setup"
    if upper in {"REJECT", "NO", "REJECTED"}:
        return "REJECT", "second opinion rejects the setup"
    return "PASS", f"unrecognized second-opinion verdict {raw!r}; treating as PASS (fail-open)"


def run_crosscheck(
    cfg: Any,
    *,
    symbol: str,
    side: str,
    entry: float,
    sl: float,
    tp: float,
    reason: str,
    journal: Any = None,
    provider: Any = None,
    token_budget: int | None = None,
) -> CrosscheckResult:
    """Run the second-opinion crosscheck.

    Fail-open: any provider/network/parse error or an exhausted token budget
    yields PASS (never blocks, never authorizes). Always writes an audit
    record when ``journal`` is supplied.
    """
    global _FREE_TOKENS_USED

    if not getattr(cfg, "enabled", False):
        return CrosscheckResult(
            verdict="SKIPPED", reason="llm_crosscheck disabled", model="")

    model = getattr(cfg, "model", None) or DEFAULT_MODEL
    timeout = float(getattr(cfg, "timeout_seconds", 30))
    max_total = int(getattr(cfg, "max_total_tokens",
                            token_budget if token_budget is not None
                            else DEFAULT_MAX_TOTAL_TOKENS))

    prov = provider or ApinexProvider(model=model)

    budget_remaining = max_total - _FREE_TOKENS_USED
    cost = getattr(prov, "max_tokens", 2048) or 2048
    if budget_remaining <= 0 or _FREE_TOKENS_USED + cost > max_total:
        result = CrosscheckResult(
            verdict="SKIPPED",
            reason="free-tier token budget exhausted; crosscheck skipped",
            model=model, capped=True)
        _audit(journal, symbol, side, result)
        return result

    system = (
        "You are a conservative, second-opinion risk reviewer for a "
        "deterministic trading system. You can only review, never execute. "
        "Return ONLY JSON: {\"verdict\": \"APPROVE\" | \"REJECT\", "
        "\"reason\": \"...\"}. Reject if risk/reward is poor, levels are "
        "illogical, or the setup looks like chasing momentum."
    )
    payload = {
        "symbol": symbol,
        "side": side,
        "entry": entry,
        "stop_loss": sl,
        "take_profit": tp,
        "technical_reason": (reason or "")[:1500],
    }

    try:
        data = prov._complete(system, payload, timeout=timeout)
        raw_verdict = str(data.get("verdict") or "")
        verdict, why = _map_verdict(raw_verdict)
        detail = str(data.get("reason") or "")[:400]
        if verdict != "PASS" and detail:
            why = f"{why}: {detail}"
        # Conservative token accounting: one completion per call; charge the
        # configured max so a long completion never overshoots the cap.
        _FREE_TOKENS_USED += prov.max_tokens
    except Exception as exc:  # fail-open
        logger.warning("LLM crosscheck failed (%s); fail-open PASS",
                       type(exc).__name__)
        verdict = "PASS"
        raw_verdict = "ERROR"
        why = f"second opinion unavailable (fail-open): {type(exc).__name__}"

    result = CrosscheckResult(
        verdict=verdict, reason=why, model=model,
        raw_verdict=raw_verdict, capped=False)
    _audit(journal, symbol, side, result)
    return result


def _audit(journal, symbol: str, side: str, result: CrosscheckResult) -> None:
    if journal is None:
        return
    try:
        journal.log_event(
            "llm_crosscheck",
            f"crosscheck verdict={result.verdict} ({result.source})",
            severity="INFO",
            source="llm",
            context={
                "kind": "llm_crosscheck",
                "instrument": symbol,
                "side": side,
                "verdict": result.verdict,
                "raw_verdict": result.raw_verdict,
                "approved": result.verdict == "PASS",
                "capped": result.capped,
                "model": result.model,
                "reason": result.reason[:400],
            },
        )
    except Exception:
        pass
