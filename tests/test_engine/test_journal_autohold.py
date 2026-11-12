"""Auto-hold sweep: PENDING signals past expiry are parked as HOLD.

This is the orchestrator's "hold" enforcement — the operator owns YES/NO,
the engine (via this sweep) owns automatically holding candidates that
would otherwise expire unanswered, so they stay reviewable.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.journal import Journal


def _seed(journal: Journal, decision_id: str, expires_iso: str,
          symbol: str = "EURUSD", status: str = "PENDING") -> None:
    journal.execute(
        "INSERT INTO signals (symbol, direction, score, bar_ts, ts, "
        "decision_id, status, strategy, timeframe, entry_price, stop_loss, "
        "take_profit, volume, expires_at, blocks_json, is_test, strategy_version) "
        "VALUES (?, 'BUY', 1.0, 1_750_000_000, "
        "'2026-11-04T10:00:00+00:00', ?, ?, 'confluence', 'M15', "
        "1.0810, 1.0800, 1.0830, 0.1, "
        "?, '{}', 0, '1.0.0')",
        (symbol, decision_id, status, expires_iso),
    )


def test_hold_expired_pending_transitions_and_logs(tmp_path):
    journal = Journal(tmp_path / "j.db")
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    _seed(journal, "expired-dec-1", past)
    _seed(journal, "future-dec-2", future, symbol="GBPUSD")

    n = journal.hold_expired_pending()

    assert n == 1
    row = journal.query_one(
        "SELECT status, decided_by FROM signals WHERE decision_id='expired-dec-1'")
    assert row["status"] == "HOLD"
    assert row["decided_by"] == "autohold"
    row2 = journal.query_one(
        "SELECT status FROM signals WHERE decision_id='future-dec-2'")
    assert row2["status"] == "PENDING"
    events = journal.query(
        "SELECT message FROM events WHERE message LIKE 'auto-held%'")
    assert len(events) == 1


def test_hold_expired_pending_idempotent(tmp_path):
    journal = Journal(tmp_path / "j.db")
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    _seed(journal, "expired-dec-1", past)

    assert journal.hold_expired_pending() == 1
    assert journal.hold_expired_pending() == 0


def test_hold_skips_non_pending_statuses(tmp_path):
    journal = Journal(tmp_path / "j.db")
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    _seed(journal, "appr-dec-1", past, status="APPROVED")

    assert journal.hold_expired_pending() == 0
    row = journal.query_one(
        "SELECT status FROM signals WHERE decision_id='appr-dec-1'")
    assert row["status"] == "APPROVED"
