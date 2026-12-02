#!/usr/bin/env python3
"""Read-only Time Machine calibration evaluation for HedgeFund.

Opens the live journal strictly read-only (WAL-safe concurrent reader),
locates timemachine_ok/error events and trades/fills, joins them, and
reports sample health, calibration, symbol breakdown, gating simulation and
a go/no-go verdict. It NEVER writes, modifies, restarts or blocks anything.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO / "data" / "engine_demo_validation.db"

# The initial manual verification event (injected before the live engine
# restart): seed=19, EURUSD, decision_id=None. Excluded from genuine runs.
MANUAL_VERIFICATION_MARKERS = (
    "decision_id is null",
)


def open_ro(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only=ON")
    return c


def iso_parse(s: str) -> datetime:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)


def collect_tm_events(c):
    rows = c.execute(
        "SELECT id, ts, message, context_json FROM events "
        "WHERE category='timemachine' ORDER BY id").fetchall()
    ok, err = [], []
    for r in rows:
        try:
            ctx = json.loads(r["context_json"]) if r["context_json"] else {}
        except Exception:
            ctx = {}
        ev = {
            "id": r["id"], "ts": r["ts"], "message": r["message"], "ctx": ctx,
            "symbol": ctx.get("symbol"), "seed": ctx.get("seed"),
            "replays": ctx.get("replays"), "decision_id": ctx.get("decision_id"),
            "p_target": ctx.get("p_target"), "p_stop": ctx.get("p_stop"),
            "p_neither": ctx.get("p_neither"), "p_green": ctx.get("p_green"),
            "avg_R": ctx.get("avg_R"), "verdict": ctx.get("verdict"),
            "pool_sessions": ctx.get("pool_sessions"),
        }
        if ctx.get("kind") == "timemachine_ok":
            ok.append(ev)
        else:
            err.append(ev)
    return ok, err


def is_manual_verification(ev) -> bool:
    # Our injected pre-restart event is the only one with a null decision_id
    # and a seed/replays matching the verification run. Genuine live runs
    # carry the signal's decision_id.
    if ev["decision_id"] is not None:
        return False
    if ev["seed"] == 19 and ev["symbol"] == "EURUSD":
        return True
    return False


def collect_trades(c):
    rows = c.execute(
        "SELECT * FROM trades ORDER BY ts").fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r["id"], "ticket": r["ticket"], "symbol": r["symbol"],
            "side": r["side"], "volume": r["volume"],
            "entry_price": r["entry_price"], "exit_price": r["exit_price"],
            "sl": r["sl"], "tp": r["tp"], "status": r["status"],
            "ts": r["ts"], "updated_at": r["updated_at"],
            "pnl": r["paper_realized_pnl"],
        })
    return out


def collect_signals(c):
    return [dict(r) for r in c.execute("SELECT * FROM signals ORDER BY id")]


def realized_r_multiple(trade, plan) -> float | None:
    """R-multiple from the closed trade, using the trade's own SL/TP."""
    entry, sl, tp = trade["entry_price"], trade["sl"], trade["tp"]
    exit_px = trade["exit_price"]
    if entry is None or exit_px is None or sl is None or tp is None:
        return None
    try:
        entry, sl, tp, exit_px = map(float, (entry, sl, tp, exit_px))
    except Exception:
        return None
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    if trade["side"] in ("BUY", "buy", "LONG"):
        return (exit_px - entry) / risk
    return (entry - exit_px) / risk


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = ap.parse_args()

    c = open_ro(args.db)

    ok_events, err_events = collect_tm_events(c)
    trades = collect_trades(c)
    signals = collect_signals(c)

    # -- Step: clean filtering -------------------------------------------
    manual = [e for e in ok_events if is_manual_verification(e)]
    live_ok = [e for e in ok_events if not is_manual_verification(e)]

    # Matched closed trades: join TM event -> trade by symbol + closest
    # post-signal execution timestamp (strictly after event ts).
    # E2E_* records are synthetic manual test fills — never counted.
    closed = [t for t in trades if t["status"] in ("CLOSED", "closed")
              and not str(t.get("ticket") or "").startswith(("777", "E2E"))
              and "E2E" not in str(t.get("comment") or "")]
    open_trades = [t for t in trades if t["status"] in ("OPEN", "open")
                   and "E2E" not in str(t.get("comment") or "")]

    matched = []
    for ev in live_ok:
        ev_ts = iso_parse(ev["ts"])
        cands = [t for t in closed if (t["symbol"] or "").upper() == (ev["symbol"] or "").upper()]
        best, best_delta = None, None
        for t in cands:
            t_ts = iso_parse(t["ts"])
            delta = (t_ts - ev_ts).total_seconds()
            if delta >= 0 and (best_delta is None or delta < best_delta):
                best, best_delta = t, delta
        matched.append({"ev": ev, "trade": best, "delta_s": best_delta})

    # Signals that have a TM-decision context but no fill (unmatched).
    live_signal_ids = {e["decision_id"] for e in live_ok if e["decision_id"]}
    unmatched_signals = [s for s in signals if not live_signal_ids or s["decision_id"] not in live_signal_ids]

    print("=" * 72)
    print("HEDGEFUND TIME MACHINE — READ-ONLY CALIBRATION EVALUATION")
    print("=" * 72)
    print(f"journal: {args.db}")
    print(f"read-only: PRAGMA query_only=ON (no writes)")
    print()

    # 1. Sample & Health -------------------------------------------------
    print("1. SAMPLE & HEALTH")
    print(f"   timemachine_ok events (raw):          {len(ok_events)}")
    print(f"     - manual verification (excluded):    {len(manual)}")
    print(f"     - genuine live runs:                 {len(live_ok)}")
    print(f"   timemachine_error events:              {len(err_events)}")
    for e in err_events[:10]:
        print(f"       {e['ts']} {e['message'][:100]}")
    print(f"   trades total:                          {len(trades)}")
    print(f"     - closed:                            {len(closed)}")
    print(f"     - open:                              {len(open_trades)}")
    print(f"   matched (TM ok -> closed trade):       {len(matched)}")
    print(f"   unmatched live signals (no fill):      {len(unmatched_signals)}")
    print()

    # 2. Calibration table -----------------------------------------------
    print("2. CALIBRATION — PREDICTED vs ACTUAL (closed trades)")
    buckets = [(0.0, 0.35, "<35"), (0.35, 0.45, "35-45"),
               (0.45, 0.55, "45-55"), (0.55, 1.01, ">55")]
    print(f"   {'bucket':<8}{'n':>4}{'avg p_target':>13}{'win rate':>10}{'avg R':>9}")
    bucket_agg = []
    for lo, hi, label in buckets:
        grp = [m for m in matched if m["trade"] is not None
               and m["ev"]["p_target"] is not None and lo <= m["ev"]["p_target"] < hi]
        if not grp:
            print(f"   {label:<8}{0:>4}{'-':>13}{'-':>10}{'-':>9}")
            continue
        n = len(grp)
        avg_p = sum(m["ev"]["p_target"] for m in grp) / n
        wins = sum(1 for m in grp if (m["trade"].get("pnl") or 0) > 0)
        win_rate = wins / n
        rs = [realized_r_multiple(m["trade"], m["ev"]) for m in grp]
        rs = [r for r in rs if r is not None]
        avg_r = sum(rs) / len(rs) if rs else None
        bucket_agg.append((label, n, avg_p, win_rate, avg_r))
        print(f"   {label:<8}{n:>4}{avg_p:>13.3f}{win_rate:>10.1%}{(avg_r if avg_r is not None else 0):>9.2f}")
    print()

    # 3. Symbol / asset-class breakdown ----------------------------------
    print("3. SYMBOL / ASSET-CLASS BREAKDOWN")
    asset = {"FX": ("EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD", "AUDUSD",
                    "NZDUSD", "GBPJPY", "EURJPY", "AUDJPY", "CHFJPY", "EURGBP",
                    "USDCNH", "USDSEK"),
             "GOLD": ("XAUUSD", "XAUAUD", "XAUEUR", "XAGUSD"),
             "CRYPTO": ("BTCUSD", "ETHUSD"),
             "OIL/IDX": ("USOIL", "NASDAQ")}
    print(f"   {'class':<10}{'symbol':<8}{'n':>4}{'wins':>5}{'win rate':>10}{'net R':>8}")
    for cls, syms in asset.items():
        cls_ms = [m for m in matched if m["trade"] is not None
                  and (m["trade"]["symbol"] or "").upper() in syms]
        if not cls_ms:
            print(f"   {cls:<10}{'-':<8}{0:>4}{0:>5}{'-':>10}{'-':>8}")
            continue
        # per-symbol
        for sym in sorted({m["trade"]["symbol"].upper() for m in cls_ms}):
            gg = [m for m in cls_ms if m["trade"]["symbol"].upper() == sym]
            n = len(gg)
            wins = sum(1 for m in gg if (m["trade"].get("pnl") or 0) > 0)
            rs = [realized_r_multiple(m["trade"], m["ev"]) for m in gg]
            rs = [r for r in rs if r is not None]
            net_r = sum(rs) if rs else 0.0
            print(f"   {cls:<10}{sym:<8}{n:>4}{wins:>5}{wins/n:>10.1%}{net_r:>8.2f}")
    print()

    # 4. Gating threshold simulation -------------------------------------
    print("4. GATING THRESHOLD SIMULATION (what-if blocking)")
    print(f"   {'rule':<28}{'blocked':>8}{'kept':>6}{'kept win rate':>16}{'net R kept':>12}{'net R blocked':>14}")
    rules = [
        ("p_target < 0.40", lambda m: (m["ev"]["p_target"] or 0) < 0.40),
        ("p_target < 0.45", lambda m: (m["ev"]["p_target"] or 0) < 0.45),
        ("p_target < p_stop", lambda m: (m["ev"]["p_target"] or 0) < (m["ev"]["p_stop"] or 0)),
    ]
    all_ms = [m for m in matched if m["trade"] is not None]
    for label, fn in rules:
        blocked = [m for m in all_ms if fn(m)]
        kept = [m for m in all_ms if not fn(m)]
        kept_win = sum(1 for m in kept if (m["trade"].get("pnl") or 0) > 0) / len(kept) if kept else float("nan")
        kept_rs = [realized_r_multiple(m["trade"], m["ev"]) for m in kept]
        kept_rs = [r for r in kept_rs if r is not None]
        blocked_rs = [realized_r_multiple(m["trade"], m["ev"]) for m in blocked]
        blocked_rs = [r for r in blocked_rs if r is not None]
        print(f"   {label:<28}{len(blocked):>8}{len(kept):>6}{kept_win:>16.1%}{sum(kept_rs):>12.2f}{sum(blocked_rs):>14.2f}")
    print()

    # 5. Go/No-Go verdict ------------------------------------------------
    print("5. GO / NO-GO VERDICT")
    n = len(all_ms)
    if n == 0:
        print("   SAMPLE SIZE = 0. No genuine live Time Machine verdicts exist yet.")
        print("   The engine process is still running the PRE-change code; the wiring")
        print("   was committed but not picked up until the engine is restarted.")
        print("   -> Recommendation: (c) keep gathering data. Do NOT promote the TM to")
        print("      a blocking gate and do NOT port it to Vector on this evidence.")
    elif n < 20:
        print(f"   SAMPLE SIZE = {n} (< 20). Statistical separation is not reliable.")
        print("   -> Recommendation: (c) gather more data; consider a minimum of ~50")
        print("      matched closed trades before any go/no-go decision.")
    else:
        # simple separation claim between low & high p_target buckets
        lo = [m for m in all_ms if (m["ev"]["p_target"] or 0) < 0.45]
        hi = [m for m in all_ms if (m["ev"]["p_target"] or 0) >= 0.45]
        lo_wr = sum(1 for m in lo if (m["trade"].get("pnl") or 0) > 0) / len(lo) if lo else float("nan")
        hi_wr = sum(1 for m in hi if (m["trade"].get("pnl") or 0) > 0) / len(hi) if hi else float("nan")
        print(f"   p_target<45% win rate {lo_wr:.1%} vs p_target>=45% win rate {hi_wr:.1%}")
        if hi_wr - lo_wr >= 0.10 and len(hi) >= 10:
            print("   -> Clear separation. Recommendation: (a) promote to an active")
            print("      blocking gate (non-blocking first, then block p_target<threshold).")
        else:
            print("   -> Separation insufficient/ambiguous. Recommendation: (c) keep")
            print("      gathering data, tune the threshold, then re-evaluate.")
    print()
    c.close()


if __name__ == "__main__":
    main()
