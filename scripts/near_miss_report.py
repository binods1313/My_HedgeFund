"""Stage 9 near-miss reporting tool (observational only).

Reads journal evaluate events (which already carry per-block agree/detail) and
reports near-misses (agree >= 3 of 5) with the failed component(s). Pure read /
write to the journal; no strategy/engine changes.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--min-agree", type=int, default=3)
    ap.add_argument("--since", default=None, help="ISO ts lower bound")
    args = ap.parse_args(argv)

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    q = """SELECT id, message, context_json, ts FROM events
           WHERE category='signal' AND message LIKE '%evaluate decision=%'"""
    params = []
    if args.since:
        q += " AND ts >= ?"
        params.append(args.since)
    q += " ORDER BY id"
    rows = conn.execute(q, params).fetchall()

    near_misses = []
    failed_counter = Counter()
    per_symbol = defaultdict(Counter)
    agree_dist = Counter()
    for r in rows:
        ctx = json.loads(r["context_json"] or "{}")
        agree = int(ctx.get("agree", -1))
        disagree = int(ctx.get("disagree", 0))
        agree_dist[agree] += 1
        if agree < args.min_agree:
            continue
        blocks = ctx.get("blocks", [])
        failed = [b["name"] for b in blocks if not b.get("agrees")]
        for f in failed:
            failed_counter[f] += 1
            per_symbol[ctx.get("symbol")][f] += 1
        near_misses.append({
            "id": r["id"], "ts": r["ts"],
            "symbol": ctx.get("symbol"), "decision": ctx.get("decision"),
            "agree": agree, "disagree": disagree,
            "failed": failed, "confidence": ctx.get("confidence"),
        })

    print(f"== NEAR-MISS REPORT (agree >= {args.min_agree}/5) ==")
    print(f"evaluations scanned: {len(rows)} | near-misses: {len(near_misses)}\n")
    for nm in near_misses[:40]:
        print(f"{nm['ts']} {nm['symbol']:8s} decision={nm['decision'] or 'NONE':5s} "
              f"agree={nm['agree']} failed={','.join(nm['failed'])}")
    print(f"\n== top failed components ==")
    for comp, n in failed_counter.most_common():
        print(f"  {comp:18s} {n}")
    print(f"\n== per-symbol failed components ==")
    for sym, cnt in sorted(per_symbol.items()):
        top = cnt.most_common(3)
        print(f"  {sym:8s} " + ", ".join(f"{c}:{n}" for c, n in top))
    print("\nagree distribution:", dict(sorted(agree_dist.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
