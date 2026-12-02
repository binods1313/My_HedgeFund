#!/usr/bin/env python3
"""Passive first-fill watcher for HedgeFund v2.

Read-only: opens the engine journal (mode=ro) and reports the FIRST real
auto-executed fill on the new code path (size-first pre-check). Silent until
a fill is detected — empty stdout sends nothing (watchdog pattern).

Usage:
    python watch_first_fill.py
"""
from __future__ import annotations

import pathlib
import sqlite3

DB = pathlib.Path(r"E:\HedgeFund_Binod_v2\data\engine_demo_validation.db")
MARKER = pathlib.Path(r"C:\ProgramData\HFProbe\last_fill_id.txt")

# Event messages that mark a real (non-failed) fill.
FILL_MESSAGES = (
    "TRADE_EXECUTED",
    "AUTO_EXECUTE_EXECUTED",
)


def main() -> None:
    if not DB.exists():
        return
    marker = 0
    if MARKER.exists():
        try:
            marker = int(MARKER.read_text(encoding="utf-8").strip() or 0)
        except Exception:
            marker = 0

    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, ts, category, message, context_json FROM events "
            "WHERE (message LIKE ? OR message LIKE ? OR message LIKE ?) "
            "AND id > ? ORDER BY id",
            (FILL_MESSAGES[0] + "%", FILL_MESSAGES[1] + "%",
             "TRADE_EXECUTED_FAILED%", marker),
        ).fetchall()
        fills = [r for r in rows
                 if not str(r["message"]).startswith("TRADE_EXECUTED_FAILED")]
        if not fills:
            return  # silent

        lines = ["🎯 *First real HF auto-executed fill detected (new code)*"]
        last = marker
        for r in fills:
            last = max(last, int(r["id"]))
            lines.append(f"- {r['ts']} | {r['message']}")
        # Show a fresh snapshot of open positions + recent TM verdicts.
        try:
            n_pos = conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
            lines.append(f"- Open positions now: {n_pos}")
        except Exception:
            pass
        try:
            tm = conn.execute(
                "SELECT COUNT(*) FROM events WHERE category='timemachine' "
                "AND context_json LIKE '%timemachine_ok%'").fetchone()[0]
            lines.append(f"- Time Machine verdicts logged (all-time): {tm}")
        except Exception:
            pass
        print("\n".join(lines))
        MARKER.write_text(str(last), encoding="utf-8")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
