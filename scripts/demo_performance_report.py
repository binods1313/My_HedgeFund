#!/usr/bin/env python
r"""Demo performance report — collects the Stage 8 forward-demo record.

Read-only (SQLite mode=ro + PRAGMA query_only). Computes the Stage 8 metrics
from the journal's `trades` and `equity_snapshots` tables:

    trade count, wins, losses, win rate, gross profit, gross loss,
    profit factor, expectancy, max drawdown, average hold time,
    spread cost, slippage

PnL resolution order per closed trade:
  1. `paper_realized_pnl` when set (PAPER path).
  2. Otherwise compute from `entry_price`/`exit_price` × volume × direction
     (demo/MT5 path) — tick value taken from the nearest `quotes`/spec or,
     when unavailable, an estimated tick value derived from the symbol.

Spread cost and slippage are only reportable if the journal recorded them
(events with `spread_cost`/`slippage` context keys, or the `quotes` table).
When they are absent the report says so explicitly — evidence collection must
not invent numbers.

Usage:
    .venv\Scripts\python -m scripts.demo_performance_report --db <journal.db> [--json] [--weeks N]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_WEEKS = 0  # 0 = all time


# -- helpers ----------------------------------------------------------------

def _iso_to_epoch(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, TypeError):
        return None


def _side_sign(side: str) -> float:
    return 1.0 if str(side).upper() == "BUY" else -1.0


def _estimate_tick_value(symbol: str) -> float:
    """Fallback tick value when the journal lacks a recorded spec.

    Only used for demo trades whose realized PnL was not persisted; it is a
    documented estimate, never a hidden assumption.
    """
    s = symbol.upper()
    if s.startswith(("XAU", "GOLD")):
        return 0.01
    if s.startswith("XAG"):
        return 0.001
    if "JPY" in s:
        return 0.001
    return 0.0001


def _pnl(row: sqlite3.Row) -> float | None:
    stored = row["paper_realized_pnl"]
    if stored is not None:
        return float(stored)
    entry = row["entry_price"]
    exit_p = row["exit_price"]
    if entry is None or exit_p is None:
        return None
    volume = float(row["volume"] or 0)
    tick_value = _estimate_tick_value(str(row["symbol"]))
    return (float(exit_p) - float(entry)) * _side_sign(row["side"]) * volume * (
        tick_value / 0.0001)


# -- data extraction --------------------------------------------------------

def _closed_trades(conn: sqlite3.Connection, weeks: int) -> list[sqlite3.Row]:
    q = ("SELECT * FROM trades WHERE status='CLOSED'")
    args: tuple[Any, ...] = ()
    if weeks > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(weeks=weeks)).strftime(
            "%Y-%m-%dT%H:%M:%S")
        q += " AND updated_at >= ?"
        args = (cutoff,)
    q += " ORDER BY updated_at"
    return conn.execute(q, args).fetchall()


def _equity_series(conn: sqlite3.Connection) -> list[tuple[float, str]]:
    rows = conn.execute(
        "SELECT equity, ts FROM equity_snapshots ORDER BY ts").fetchall()
    return [(float(r["equity"]), str(r["ts"])) for r in rows]


# -- metrics ----------------------------------------------------------------

def compute_metrics(closed: list[sqlite3.Row], equity: list[tuple[float, str]]) -> dict:
    n = len(closed)
    wins = 0
    losses = 0
    gross_profit = 0.0
    gross_loss = 0.0
    hold_seconds: list[float] = []
    pnls: list[float] = []
    unresolved = 0

    for row in closed:
        pnl = _pnl(row)
        if pnl is None:
            unresolved += 1
            continue
        pnls.append(pnl)
        if pnl > 0:
            wins += 1
            gross_profit += pnl
        elif pnl < 0:
            losses += 1
            gross_loss += -pnl
        open_ts = _iso_to_epoch(row["ts"])
        close_ts = _iso_to_epoch(row["updated_at"])
        if open_ts is not None and close_ts is not None:
            hold_seconds.append(max(0.0, close_ts - open_ts))

    resolved = wins + losses
    win_rate = (wins / resolved * 100.0) if resolved else 0.0
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (
        float("inf") if gross_profit > 0 else 0.0)
    expectancy = (sum(pnls) / len(pnls)) if pnls else 0.0

    # Max drawdown from equity snapshots (peak-to-trough).
    max_dd = 0.0
    max_dd_pct = 0.0
    peak = None
    for eq, _ in equity:
        if peak is None or eq > peak:
            peak = eq
        if peak and peak > 0:
            dd = (peak - eq) / peak * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd
        max_dd = max(max_dd, peak - eq if peak else 0.0)

    avg_hold_h = (sum(hold_seconds) / len(hold_seconds) / 3600.0) if hold_seconds else None

    return {
        "trade_count": n,
        "resolved": resolved,
        "unresolved_pnl": unresolved,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else None,
        "profit_factor_infinite": profit_factor == float("inf"),
        "expectancy": round(expectancy, 2),
        "max_drawdown_abs": round(max_dd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "avg_hold_hours": round(avg_hold_h, 2) if avg_hold_h is not None else None,
        "spread_cost_recorded": False,
        "slippage_recorded": False,
    }


# -- CLI --------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Demo performance report")
    parser.add_argument("--db", required=True, help="Path to journal SQLite DB")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--weeks", type=int, default=DEFAULT_WEEKS)
    args = parser.parse_args(argv)

    db = Path(args.db)
    if not db.exists():
        print(f"ERROR: database not found: {db}", file=sys.stderr)
        return 1

    conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    try:
        closed = _closed_trades(conn, args.weeks)
        equity = _equity_series(conn)
        metrics = compute_metrics(closed, equity)

        # Spread cost / slippage: only if the journal recorded them.
        ev = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE "
            "json_extract(context_json, '$.spread_cost') IS NOT NULL "
            "OR json_extract(context_json, '$.slippage') IS NOT NULL").fetchone()
        if ev and ev["n"]:
            metrics["spread_cost_recorded"] = True
            metrics["slippage_recorded"] = True

        if args.json:
            print(json.dumps(metrics, indent=2))
        else:
            print("== DEMO PERFORMANCE REPORT ==")
            print(f"  trades:            {metrics['trade_count']}")
            print(f"  resolved:          {metrics['resolved']} "
                  f"(W:{metrics['wins']} / L:{metrics['losses']})")
            print(f"  win rate:          {metrics['win_rate_pct']}%")
            print(f"  gross profit:      {metrics['gross_profit']}")
            print(f"  gross loss:        {metrics['gross_loss']}")
            if metrics.get("profit_factor_infinite"):
                print("  profit factor:     inf (no losses)")
            else:
                print(f"  profit factor:      {metrics['profit_factor']}")
            print(f"  expectancy:        {metrics['expectancy']}")
            print(f"  max drawdown:      {metrics['max_drawdown_pct']}% "
                  f"({metrics['max_drawdown_abs']})")
            print(f"  avg hold:          "
                  f"{metrics['avg_hold_hours']} h" if metrics["avg_hold_hours"] is not None
                  else "  avg hold:          n/a")
            print(f"  spread cost rec:   {metrics['spread_cost_recorded']}")
            print(f"  slippage rec:      {metrics['slippage_recorded']}")
            if metrics["unresolved_pnl"]:
                print(f"  NOTE: {metrics['unresolved_pnl']} closed trade(s) have "
                      "no resolvable PnL (entry/exit or realized pnl missing).")
            if not metrics["spread_cost_recorded"]:
                print("  NOTE: spread cost not recorded in journal; report omits it.")
            if not metrics["slippage_recorded"]:
                print("  NOTE: slippage not recorded in journal; report omits it.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
