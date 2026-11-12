"""Scan-cycle -> Telegram approval wiring.

Proves the Stage-9 wiring fix: when a PENDING signal passes the risk
pre-check and is written, the scan cycle calls ``send_approval_message``
with a PendingTrade whose ``trade_id`` equals the signal's decision_id
(so YES/NO routes back to APPROVE_SIGNAL/REJECT_SIGNAL).

Also proves fail-open: if Telegram is unavailable, the signal is still
written and the cycle completes normally.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd

from engine.journal import Journal
from engine.scan_cycle import ScanCycle
from engine.state import STATE_IDLE, StateMachine

STAMP = "2026-11-04T10:00:00+00:00"
BAR_TS = 1_750_000_000


def make_state(journal) -> StateMachine:
    state = StateMachine(journal)
    state.transition(STATE_IDLE, "ENABLE_AI")
    return state


def make_df(n: int = 300) -> pd.DataFrame:
    rng = __import__("numpy").random.default_rng(7)
    close = 1.08 + rng.normal(0, 0.0002, n).cumsum()
    return pd.DataFrame({
        "time": pd.date_range("2026-10-01", periods=n, freq="15min"),
        "open": close, "high": close + 0.0003, "low": close - 0.0003,
        "close": close, "tick_volume": rng.integers(100, 2000, n).astype(float),
    })


def make_signal():
    return SimpleNamespace(
        direction="BUY", price=1.0810, stop_loss=1.0800,
        take_profit=1.0830, is_actionable=True, confidence=80.0,
        blocks=[], reject_reason=None, strategy_version="1.0.0",
    )


def run_cycle(journal, *, telegram_sent=True):
    view = {"market_open": True, "stale": False,
            "bar_ts": STAMP, "trade_mode": 4,
            "bid": 1.0810, "ask": 1.0812}
    read_history = MagicMock(return_value=make_df())
    evaluate_strategy = MagicMock(return_value=make_signal())
    build_order_intent = MagicMock(return_value=(0.1, "", []))

    scanner = ScanCycle(
        symbols=["EURUSD"], interval_seconds=0, broker_offset_seconds=0,
    )

    with patch("engine.notifications.telegram_service.send_approval_message",
               new=AsyncMock(return_value=telegram_sent)) as mock_send:
        scanner.run(
            state=make_state(journal),
            journal=journal,
            read_market=lambda symbols: {"symbols": {"EURUSD": view}},
            mode="PAPER",
            read_history=read_history,
            evaluate_strategy=evaluate_strategy,
            build_order_intent=build_order_intent,
            utc_now_epoch=float(BAR_TS),
        )
    return mock_send


def test_pending_signal_triggers_telegram_approval(tmp_path):
    journal = Journal(tmp_path / "j.db")
    mock_send = run_cycle(journal)

    assert mock_send.called
    trade = mock_send.call_args.args[0]
    assert trade.symbol == "EURUSD"
    assert trade.direction == "BUY"
    assert trade.entry == 1.0810
    assert trade.stop_loss == 1.0800
    assert trade.take_profit == 1.0830
    assert trade.lot_size == 0.1
    assert trade.confidence == 80.0
    # trade id == decision id -> YES/NO routes back to APPROVE/REJECT_SIGNAL
    row = journal.query_one(
        "SELECT decision_id FROM signals WHERE status='PENDING' AND symbol='EURUSD'")
    assert row is not None
    assert trade.trade_id == row["decision_id"]


def test_telegram_failure_is_fail_open(tmp_path):
    journal = Journal(tmp_path / "j.db")
    mock_send = run_cycle(journal, telegram_sent=False)

    assert mock_send.called
    row = journal.query_one("SELECT status FROM signals WHERE symbol='EURUSD'")
    assert row["status"] == "PENDING"
