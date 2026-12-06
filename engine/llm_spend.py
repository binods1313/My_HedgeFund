"""LLM token/spend ledger.

Records every provider completion's ``usage`` (from the API response — the
authoritative token counts) into a JSON ledger, and rolls them up per day and
per month. Used to answer "how many tokens per call" and "how much is spent per
day/month".

Cost estimation uses a price table below (USD per 1M tokens). Prices are
ESTIMATES for tracking; token counts are exact from the provider. Free-tier
models (Apinex free/*) are priced at 0.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "data" / "llm_spend_ledger.json"

#: Estimated USD per 1M tokens (prompt, completion). Keep updated with
#: published pricing; unknown providers/models default to 0 with a flag.
PRICE_PER_1M = {
    "deepseek": {"prompt": 0.27, "completion": 1.10},   # ~DeepSeek chat-class
    "apinex": {"prompt": 0.0, "completion": 0.0},        # free tier
    "openrouter": {"prompt": 0.0, "completion": 0.0},    # varies; 0 until set
    "groq": {"prompt": 0.0, "completion": 0.0},
    "xai": {"prompt": 0.0, "completion": 0.0},
}


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> list[dict]:
    if not LEDGER.exists():
        return []
    try:
        data = json.loads(LEDGER.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(rows: list[dict]) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(rows, indent=2), encoding="utf-8")


def record_usage(provider: str, model: str, usage: dict | None) -> dict:
    """Append one ledger row from a provider ``usage`` blob. Never raises."""
    row = {
        "ts": _iso_now(),
        "date": _iso_now()[:10],
        "provider": provider,
        "model": model,
        "prompt_tokens": int(usage.get("prompt_tokens") or 0) if usage else 0,
        "completion_tokens": int(usage.get("completion_tokens") or 0) if usage else 0,
        "total_tokens": int(usage.get("total_tokens") or 0) if usage else 0,
    }
    price = PRICE_PER_1M.get(provider, {"prompt": 0.0, "completion": 0.0})
    row["est_cost_usd"] = round(
        row["prompt_tokens"] / 1_000_000 * price["prompt"]
        + row["completion_tokens"] / 1_000_000 * price["completion"], 6)
    try:
        rows = _load()
        rows.append(row)
        rows = rows[-5000:]     # bound the file
        _save(rows)
    except Exception:
        pass
    return row


def spend_summary(day: str | None = None, month: str | None = None) -> dict:
    """Summarize tokens/cost. day=YYYY-MM-DD, month=YYYY-MM (UTC)."""
    rows = _load()
    out = {
        "total_calls": len(rows),
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "est_cost_usd": 0.0,
        "per_provider": {},
    }
    for r in rows:
        d = r.get("date", "")
        if day and d != day:
            continue
        if month and not d.startswith(month):
            continue
        out["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        out["completion_tokens"] += int(r.get("completion_tokens") or 0)
        out["total_tokens"] += int(r.get("total_tokens") or 0)
        out["est_cost_usd"] += float(r.get("est_cost_usd") or 0.0)
        p = r.get("provider", "?")
        pp = out["per_provider"].setdefault(p, {
            "calls": 0, "total_tokens": 0, "est_cost_usd": 0.0})
        pp["calls"] += 1
        pp["total_tokens"] += int(r.get("total_tokens") or 0)
        pp["est_cost_usd"] += float(r.get("est_cost_usd") or 0.0)
    out["est_cost_usd"] = round(out["est_cost_usd"], 4)
    for pp in out["per_provider"].values():
        pp["est_cost_usd"] = round(pp["est_cost_usd"], 4)
    return out
