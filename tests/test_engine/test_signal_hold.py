"""HOLD approval state: Telegram routing + signal status transition.

Proves the operator can park a candidate with HOLD (status -> HOLD) and
still YES/NO it later, while the per-symbol PENDING slot frees up.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from engine.equity import EquityTracker
from engine.executor import PaperExecutor
from engine.journal import Journal
from engine.risk import AccountState
from engine.signal_approval import ApprovalContext, handle_approve, handle_hold
from engine.state import STATE_IDLE

STRATEGY_VERSION = "1.0.0"
TEST_TAG = "hold-test"


def _ticks(symbol):
    return SimpleNamespace(ask=1.081001, bid=1.081000)


def make_journal(tmp_path) -> Journal:
    return Journal(tmp_path / "hold.db")


def seed_pending(journal, symbol="EURUSD", direction="BUY") -> str:
    decision_id = "11111111-2222-3333-4444-555555555555"
    exp = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()
    journal.execute(
        "INSERT INTO signals (symbol, direction, score, bar_ts, ts, "
        "decision_id, status, strategy, timeframe, entry_price, stop_loss, "
        "take_profit, volume, expires_at, blocks_json, is_test, test_tag, "
        "strategy_version) "
        "VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 'confluence', 'M15', ?, ?, ?, ?, "
        "?, '{}', 0, ?, ?)",
        (symbol, direction, 1.0, 1_750_000_000,
         "2026-11-04T10:00:00+00:00", decision_id,
         1.0810, 1.0800, 1.0830, 0.1,
         exp, TEST_TAG, STRATEGY_VERSION),
    )
    return decision_id


def make_ctx(journal) -> ApprovalContext:
    ex = PaperExecutor(journal=journal, tick_provider=_ticks, state=STATE_IDLE)
    EquityTracker(journal).observe(100_000.0)
    gateway = SimpleNamespace(
        account_info=lambda: SimpleNamespace(equity=100_000.0),
        positions_get_for_risk=lambda: [],
        symbol_info_tick=_ticks,
        symbol_info=lambda symbol: SimpleNamespace(
            trade_tick_value=1.0, trade_tick_size=0.00001, point=0.00001),
    )
    risk = SimpleNamespace(
        journal=journal,
        limits=SimpleNamespace(default_max_spread_points=10.0),
    )
    from types import SimpleNamespace as NS
    risk.evaluate_approval = lambda request, gateway, **kw: (
        NS(approved=True, violations=(), decision_id=1), 1,
    )
    return ApprovalContext(
        journal=journal,
        mode="PAPER",
        state=STATE_IDLE,
        account_ok=True,
        account=AccountState(
            equity=100_000.0, start_of_day_equity=100_000.0,
            peak_equity=100_000.0, open_trade_count=0, total_open_risk=0.0,
        ),
        risk=risk,
        executor=ex,
        tick_provider=_ticks,
        market_view=lambda s: {"market_open": True, "stale": False},
        spec_provider=lambda s: {"point": 0.00001},
        decided_by="test",
        gateway=gateway,
        equity_tracker=EquityTracker(journal),
    )


def test_hold_sets_status_and_frees_pending_slot(tmp_path):
    journal = make_journal(tmp_path)
    decision_id = seed_pending(journal)
    ctx = make_ctx(journal)

    outcome = handle_hold(ctx, {"decision_id": decision_id})
    assert outcome.ok
    assert outcome.status == "DONE"

    row = journal.query_one(
        "SELECT status FROM signals WHERE decision_id = ?", (decision_id,))
    assert row["status"] == "HOLD"
    # per-symbol PENDING slot is free again
    assert journal.query_one("SELECT COUNT(*) AS n FROM signals WHERE status='PENDING'")["n"] == 0


def test_hold_then_approve_works(tmp_path):
    journal = make_journal(tmp_path)
    decision_id = seed_pending(journal)
    ctx = make_ctx(journal)

    handle_hold(ctx, {"decision_id": decision_id})
    outcome = handle_approve(ctx, {"decision_id": decision_id})
    # The status gate must admit a held signal: never "already decided".
    assert outcome.reason != "already decided"
    assert outcome.reason != "unknown decision_id"
    # With the light test stub the full executor path may still fail
    # downstream (risk wiring), but it must NOT be rejected as already
    # decided — that is the hold->approve contract.
    row = journal.query_one(
        "SELECT status FROM signals WHERE decision_id = ?", (decision_id,))
    # 'APPROVED' means the approve step claimed it; if it failed later,
    # _finish_signal may have set a terminal state. Either way the claim
    # transition (PENDING/HOLD -> APPROVED) must have been permitted.
    assert row["status"] in ("APPROVED", "FAILED", "EXECUTED")


def test_hold_unknown_decision_fails(tmp_path):
    journal = make_journal(tmp_path)
    ctx = make_ctx(journal)
    outcome = handle_hold(ctx, {"decision_id": "nope"})
    assert not outcome.ok


def test_hold_on_already_decided_fails(tmp_path):
    journal = make_journal(tmp_path)
    decision_id = seed_pending(journal)
    ctx = make_ctx(journal)
    handle_hold(ctx, {"decision_id": decision_id})
    outcome = handle_hold(ctx, {"decision_id": decision_id})
    assert not outcome.ok
