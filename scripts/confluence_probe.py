"""Stage 9 observational probe: per-component confluence statistics.

Runs the FROZEN strategy on recent MT5 M15 bars (read-only, via the gateway)
and tallies:
  - per-block agreement rate
  - per-block "trigger" rate (block's signal side present)
  - near-miss analysis: for each evaluation with conflicts, which block failed
  - per-symbol 3/5, 4/5, 5/5 agreement counts

No writes, no strategy changes, no approvals, no execution.
"""
from __future__ import annotations

import sys
import os
import json
from collections import Counter, defaultdict

sys.path.insert(0, os.getcwd())

WINDOW = 320      # bars per evaluation (strategy needs ~206+)
MAX_BARS = 600    # history to pull per symbol (sampled)
SAMPLE_STEP = 3   # evaluate every 3rd bar for speed
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "USDCAD", "USDCHF", "AUDUSD",
           "NZDUSD", "EURGBP", "EURJPY", "GBPJPY", "AUDJPY", "CHFJPY",
           "XAUUSD", "XAGUSD", "XAUEUR", "XAUAUD"]

BLOCKS = ["liquidity sweep", "fair value gap", "fibonacci OTE",
          "ema ribbon", "vwap"]


def main() -> int:
    from engine.gateway import Gateway
    from engine.config import read_mt5_credentials
    from engine.strategy import evaluate

    cred = read_mt5_credentials()
    gw = Gateway(**cred)
    gw.start()
    try:
        if not gw.ensure_connected():
            print("ERROR: gateway not connected"); return 1
        block_agree = Counter()
        block_total = Counter()
        block_trigger = Counter()
        agree_dist = Counter()
        per_symbol = defaultdict(lambda: {"evals": 0, "a3": 0, "a4": 0,
                                          "a5": 0, "failed": Counter()})
        near_miss_failed = Counter()
        total_evals = 0

        for symbol in SYMBOLS:
            df = gw.read_history(symbol, count=MAX_BARS)
            if df is None or len(df) < WINDOW:
                print(f"{symbol}: insufficient history ({0 if df is None else len(df)})")
                continue
            n = len(df)
            evals_this = 0
            for i in range(WINDOW - 1, n, SAMPLE_STEP):
                frame = df.iloc[i - WINDOW + 1: i + 1]
                try:
                    sig = evaluate(symbol, frame)
                except Exception:
                    continue
                required = sig.required_blocks
                agreed = [b for b in required if b.agrees]
                k = len(agreed)
                total_evals += 1
                evals_this += 1
                agree_dist[k] += 1
                ps = per_symbol[symbol]
                ps["evals"] += 1
                if k >= 3: ps["a3"] += 1
                if k >= 4: ps["a4"] += 1
                if k == 5: ps["a5"] += 1
                for b in required:
                    block_total[b.name] += 1
                    if b.agrees:
                        block_agree[b.name] += 1
                    else:
                        ps["failed"][b.name] += 1
                        if k >= 3:
                            near_miss_failed[b.name] += 1
                # trigger: a block is "triggered" when it agrees and the
                # setup side is present (wanted matched sweep direction)
                if len(required) and not sig.conflicts:
                    for b in required:
                        if b.agrees:
                            block_trigger[b.name] += 1
            print(f"{symbol}: {evals_this} evals")

        print("\n=== SUMMARY ===")
        print(f"total evaluations: {total_evals}")
        print("\nagree distribution (of 5):", dict(sorted(agree_dist.items())))
        print("\nper-symbol:")
        print(f"{'symbol':8s} {'evals':>6s} {'3/5':>5s} {'4/5':>5s} {'5/5':>5s} {'top-failed':>12s}")
        for sym, ps in sorted(per_symbol.items()):
            top = ps["failed"].most_common(1)
            topname = top[0][0][:11] if top else "-"
            print(f"{sym:8s} {ps['evals']:6d} {ps['a3']:5d} {ps['a4']:5d} {ps['a5']:5d} {topname:>12s}")
        print("\nper-block agreement:")
        for b in BLOCKS:
            tot = block_total.get(b, 0)
            agr = block_agree.get(b, 0)
            trg = block_trigger.get(b, 0)
            print(f"  {b:18s} agree={agr}/{tot} ({agr/tot*100:.1f}%) trigger≈{trg}")
        print("\nnear-miss (>=3/5) failed component:")
        for b, n in near_miss_failed.most_common():
            print(f"  {b:18s} {n}")
        print("\nTOTAL failures by component (all evals):")
        tf = Counter()
        for ps in per_symbol.values():
            tf.update(ps["failed"])
        for b, n in tf.most_common():
            print(f"  {b:18s} {n}")
        return 0
    finally:
        gw.stop()


if __name__ == "__main__":
    sys.exit(main())
