"""Print LLM spend summary: today, this month, and per-call token usage.

Usage: python scripts/llm_spend.py [--today] [--month YYYY-MM] [--calls N]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.llm_spend import LEDGER, spend_summary  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", action="store_true", help="show today (UTC)")
    ap.add_argument("--month", default=None, help="show month, e.g. 2026-12")
    ap.add_argument("--calls", type=int, default=0,
                    help="show last N call-level rows")
    args = ap.parse_args()

    if args.month:
        s = spend_summary(month=args.month)
        label = f"month {args.month}"
    elif args.today:
        s = spend_summary(day=__import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).strftime("%Y-%m-%d"))
        label = "today (UTC)"
    else:
        s = spend_summary()
        label = "all time"

    print(f"=== LLM spend — {label} ===")
    print(f"  calls:            {s['total_calls']}")
    print(f"  prompt tokens:     {s['prompt_tokens']:,}")
    print(f"  completion tokens: {s['completion_tokens']:,}")
    print(f"  total tokens:      {s['total_tokens']:,}")
    print(f"  est cost (USD):    ${s['est_cost_usd']:.4f}")
    for prov, pp in s["per_provider"].items():
        print(f"    {prov}: {pp['calls']} calls, {pp['total_tokens']:,} tokens, "
              f"${pp['est_cost_usd']:.4f}")

    if args.calls > 0:
        rows = json.loads(LEDGER.read_text(encoding="utf-8"))[-args.calls:]
        print(f"\n=== last {len(rows)} call(s) ===")
        for r in rows[-args.calls:]:
            print(f"  {r.get('ts','')[:19]}  {r.get('provider'):10s} "
                  f"{r.get('model',''):28s} prompt={r.get('prompt_tokens')} "
                  f"completion={r.get('completion_tokens')} "
                  f"total={r.get('total_tokens')}  "
                  f"est=${r.get('est_cost_usd',0):.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
