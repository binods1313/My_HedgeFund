"""Stage 9 Ops data access — read-only journal queries.

All reads open the journal with `mode=ro` + `PRAGMA query_only`. Nothing here
writes, creates, or mutates any table. No strategy/execution/risk logic is
touched — this is pure reporting over existing journal data.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# The live validation journal is the demo session DB when present; otherwise
# fall back to the configured engine DB.
_VALIDATION_DB = Path("data/engine_demo_validation.db")


def ops_db_path() -> Path:
    if _VALIDATION_DB.exists():
        return _VALIDATION_DB.resolve()
    from engine.journal import resolve_db_path
    from engine.config import load_engine_config
    return Path(resolve_db_path(load_engine_config().engine.db_path))


def _ro_conn(db_path: Path):
    conn = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _today_start_iso() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT00:00:00")


# ---------------------------------------------------------------- candidates
def read_candidates(limit: int = 60) -> list[dict[str, Any]]:
    db = ops_db_path()
    if not db.exists():
        return []
    with closing(_ro_conn(db)) as conn:
        rows = conn.execute(
            "SELECT id, symbol, direction, score, status, ts, "
            "entry_price, stop_loss, take_profit, volume, blocks_json "
            "FROM signals ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["blocks"] = json.loads(d.get("blocks_json") or "[]")
        except (TypeError, ValueError):
            d["blocks"] = []
        d["confluence"] = sum(1 for b in d["blocks"] if b.get("agrees"))
        out.append(d)
    return out


# -------------------------------------------------------------- near misses
def read_near_misses(limit: int = 80, min_agree: int = 3) -> list[dict[str, Any]]:
    db = ops_db_path()
    if not db.exists():
        return []
    with closing(_ro_conn(db)) as conn:
        rows = conn.execute(
            "SELECT id, message, context_json, ts FROM events "
            "WHERE category='signal' AND message LIKE '%evaluate decision=%' "
            "ORDER BY id DESC LIMIT ?", (limit * 6,)
        ).fetchall()
    out = []
    for r in rows:
        try:
            ctx = json.loads(r["context_json"] or "{}")
        except (TypeError, ValueError):
            continue
        agree = int(ctx.get("agree", -1))
        if agree < min_agree:
            continue
        blocks = ctx.get("blocks", [])
        failed = [b.get("name") for b in blocks if not b.get("agrees")]
        out.append({
            "ts": r["ts"], "symbol": ctx.get("symbol"),
            "decision": ctx.get("decision"), "agree": agree,
            "failed": ", ".join(failed or []),
        })
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------- scanner health
def read_scanner_health() -> dict[str, Any]:
    db = ops_db_path()
    empty = {"scans_today": 0, "evals_today": 0, "a3": 0, "a4": 0,
             "a5": 0, "last_eval": None}
    if not db.exists():
        return empty
    day = _today_start_iso()
    with closing(_ro_conn(db)) as conn:
        scans = conn.execute(
            "SELECT COUNT(*) n FROM events WHERE category='state' "
            "AND message='IDLE -> SCANNING' AND ts >= ?", (day,)
        ).fetchone()["n"]
        evals = conn.execute(
            "SELECT COUNT(*) n FROM events WHERE category='signal' "
            "AND message LIKE '%evaluate decision=%' AND ts >= ?", (day,)
        ).fetchone()["n"]
        last = conn.execute(
            "SELECT ts FROM events WHERE category='signal' "
            "AND message LIKE '%evaluate decision=%' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        a3 = a4 = a5 = 0
        for r in conn.execute(
                "SELECT context_json FROM events WHERE category='signal' "
                "AND message LIKE '%evaluate decision=%' AND ts >= ?", (day,)):
            try:
                agree = int(json.loads(r["context_json"] or "{}").get("agree", -1))
            except (TypeError, ValueError):
                continue
            if agree >= 3:
                a3 += 1
            if agree >= 4:
                a4 += 1
            if agree >= 5:
                a5 += 1
    return {
        "scans_today": scans, "evals_today": evals,
        "a3": a3, "a4": a4, "a5": a5,
        "last_eval": last["ts"] if last else None,
    }


# ------------------------------------------------------------ approval queue
def read_approval_queue(limit: int = 40) -> list[dict[str, Any]]:
    db = ops_db_path()
    if not db.exists():
        return []
    with closing(_ro_conn(db)) as conn:
        rows = conn.execute(
            "SELECT id, symbol, direction, score, ts, expires_at, "
            "entry_price, stop_loss, take_profit, volume "
            "FROM signals WHERE status='PENDING' "
            "ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------------------- validation metrics
def read_validation_metrics() -> dict[str, Any]:
    db = ops_db_path()
    empty = {"candidates": 0, "approvals_sent": 0, "approvals_accepted": 0,
             "trades_executed": 0, "open_positions": 0, "closed_positions": 0}
    if not db.exists():
        return empty
    with closing(_ro_conn(db)) as conn:
        candidates = conn.execute("SELECT COUNT(*) n FROM signals").fetchone()["n"]
        # approvals sent = telegram approval-layer enabled history; we count
        # the first "Telegram approval layer initialized" per session is
        # misleading, so count approved risk decisions + executed lifecycle.
        sent = conn.execute(
            "SELECT COUNT(*) n FROM risk_decisions WHERE approved=1"
        ).fetchone()["n"]
        # Approvals accepted = approval tokens issued while processing a
        # candidate (human YES or the auto-execute path). The text-matching
        # version used to also count TRADE_EXECUTED_FAILED. Tokens are
        # recorded for every attempted submission; they are NOT a request
        # for human action.
        try:
            accepted = conn.execute(
                "SELECT COUNT(*) n FROM human_approvals"
            ).fetchone()["n"]
        except sqlite3.OperationalError:
            accepted = conn.execute(
                "SELECT COUNT(*) n FROM events "
                "WHERE message='TRADE_EXECUTED' OR message LIKE 'order filled%'"
            ).fetchone()["n"]
        try:
            trades = conn.execute("SELECT COUNT(*) n FROM trades").fetchone()["n"]
            closed = conn.execute(
                "SELECT COUNT(*) n FROM trades WHERE status='CLOSED'"
            ).fetchone()["n"]
            openp = conn.execute("SELECT COUNT(*) n FROM positions").fetchone()["n"]
        except sqlite3.OperationalError:
            trades = closed = openp = 0
    return {
        "candidates": candidates, "approvals_sent": sent,
        "approvals_accepted": accepted, "trades_executed": trades,
        "open_positions": openp, "closed_positions": closed,
    }
