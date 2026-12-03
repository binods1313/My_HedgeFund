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
  - Rejections are categorized (RR / OTE / CHASE / LEVEL / OTHER) and the
    high-risk categories are logged as WARNING for human scrutiny. This is
    a policy signal, never an auto-block.
"""
from __future__ import annotations

import json as _json
import logging
from dataclasses import dataclass, field
from pathlib import Path as _Path
from typing import Any

from engine.llm_providers import ApinexProvider

logger = logging.getLogger(__name__)

#: Free-tier one-time allowance is 10M tokens; default cap is conservative.
DEFAULT_MAX_TOTAL_TOKENS = 500_000
DEFAULT_MODEL = "free/deepseek-v4.1-flash"

#: Reject categories that warrant human scrutiny (policy signal, not a block).
ALERT_CATEGORIES = ("RR", "OTE")

#: Where the agreement tracker accumulates rows (JSON, data/).
DEFAULT_AGREEMENT_FILE = _Path("data") / "llm_crosscheck_agreement.json"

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
    category: str = ""          # RR | OTE | CHASE | LEVEL | OTHER | ""


def categorize_reject(reason: str) -> str:
    """Classify an Apinex rejection reason into a policy category."""
    rl = (reason or "").lower()
    if "ote" in rl or "fibonacci" in rl:
        return "OTE"
    if "risk-reward" in rl or "risk/reward" in rl or "1:" in rl:
        return "RR"
    if "chasing" in rl or "momentum" in rl:
        return "CHASE"
    if "level" in rl or "position" in rl:
        return "LEVEL"
    return "OTHER"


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
    tracker_path=None,
    deepseek_verdict: str | None = None,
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
        raw_verdict=raw_verdict, capped=False,
        category=categorize_reject(why) if verdict == "REJECT" else "")
    _audit(journal, symbol, side, result)
    _record_agreement(symbol, side, result,
                      deepseek_verdict=deepseek_verdict, path=tracker_path)
    return result


def _record_agreement(
    symbol: str, side: str, result: CrosscheckResult,
    deepseek_verdict: str | None = None, path=None,
) -> None:
    """Append one row to the agreement tracker (JSON, data/).

    The tracker is a lightweight accumulator for the joint reliability/policy
    note. Rows are bounded to the most recent 500. Gated by the same flag as
    the crosscheck (run_crosscheck returns before this when disabled).
    """
    if result.verdict == "SKIPPED" and result.model == "":
        # disabled -> nothing to track
        return
    f = _Path(path) if path is not None else DEFAULT_AGREEMENT_FILE
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        if f.exists():
            try:
                rows = _json.loads(f.read_text(encoding="utf-8"))
                if not isinstance(rows, list):
                    rows = []
            except Exception:
                rows = []
        rows.append({
            "ts": __import__("datetime").datetime.now().isoformat(),
            "instrument": symbol,
            "side": side,
            "apinex_verdict": result.verdict,
            "category": result.category,
            "reason": result.reason[:400],
            "capped": result.capped,
            "model": result.model,
            "deepseek_verdict": deepseek_verdict,
        })
        rows = rows[-500:]
        f.write_text(_json.dumps(rows, indent=2), encoding="utf-8")
    except Exception:
        pass


def agreement_summary(path=None) -> dict:
    """Aggregate the tracker rows into counts for the joint policy note."""
    f = _Path(path) if path is not None else DEFAULT_AGREEMENT_FILE
    rows = []
    if f.exists():
        try:
            rows = _json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            rows = []
    if not isinstance(rows, list):
        rows = []
    total = len(rows)
    apinex_pass = sum(1 for r in rows if r.get("apinex_verdict") == "PASS")
    apinex_reject = sum(1 for r in rows if r.get("apinex_verdict") == "REJECT")
    apinex_skip = sum(1 for r in rows if r.get("apinex_verdict") == "SKIPPED")
    cat = {}
    for r in rows:
        if r.get("apinex_verdict") != "REJECT":
            continue
        c = r.get("category") or "OTHER"
        cat[c] = cat.get(c, 0) + 1
    agreed = 0
    compared = 0
    for r in rows:
        ds = r.get("deepseek_verdict")
        if not ds or ds.startswith("ERR:"):
            continue
        compared += 1
        ax = r.get("apinex_verdict")
        if ax == "PASS" and ds == "PASS":
            agreed += 1
        elif ax == "REJECT" and ds == "REJECT":
            agreed += 1
    return {
        "total": total,
        "apinex_pass": apinex_pass,
        "apinex_reject": apinex_reject,
        "apinex_skip": apinex_skip,
        "categories": cat,
        "deepseek_compared": compared,
        "deepseek_agreed": agreed,
        "path": str(f),
    }


def _audit(journal, symbol: str, side: str, result: CrosscheckResult) -> None:
    if journal is None:
        return
    try:
        severity = "INFO"
        if result.verdict == "REJECT" and result.category in ALERT_CATEGORIES:
            severity = "WARNING"   # policy signal for human scrutiny, not a block
        journal.log_event(
            "llm_crosscheck",
            f"crosscheck verdict={result.verdict} ({result.source})"
            + (f" category={result.category}" if result.category else ""),
            severity=severity,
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
                "category": result.category,
                "reason": result.reason[:400],
            },
        )
    except Exception:
        pass
