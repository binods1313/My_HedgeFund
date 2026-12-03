"""Scan-cycle -> Telegram approval wiring.

Proves the Stage-9 wiring fix: when a PENDING signal passes the risk
pre-check and is written, the scan cycle calls ``send_approval_message``
with a PendingTrade whose ``trade_id`` equals the signal's decision_id
(so YES/NO routes back to APPROVE_SIGNAL/REJECT_SIGNAL).

Also proves fail-open: if Telegram is unavailable, the signal is still
written and the cycle completes normally.
"""
from __future__ import annotations

import json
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


def test_demo_connector_registers_fingerprint_bound_pending(tmp_path):
    """When the engine exposes a demo connector, a PENDING signal is
    registered as a fingerprint-bound pending trade (stage5) before the
    Telegram prompt is sent — so a YES can execute through the demo gate."""
    from engine.account_guard import Fingerprint
    from engine.demo_connector import DemoConnector
    from engine.equity import EquityTracker
    from engine.executor import LiveExecutor
    from engine.risk import RiskEngine, RiskLimits
    from engine.gateway import OrderOutcome, OrderResult, Resolution
    from types import SimpleNamespace as NS

    journal = Journal(tmp_path / "wiring.db")

    class FakeGateway:
        trade_mode = 0
        login = 123
        server = "Demo"
        currency = "USD"
        positions = []
        spread_points = 2
        sent = []
        def account_info(self):
            return NS(login=self.login, server=self.server, currency=self.currency,
                      trade_mode=self.trade_mode, equity=9900.0)
        def symbol_info(self, symbol):
            return NS(point=0.00001, trade_tick_value=1.0, trade_tick_size=0.00001)
        def symbol_info_tick(self, symbol):
            return NS(bid=1.08098, ask=1.0810)
        def positions_get_for_risk(self):
            return self.positions
        def send_order(self, payload):
            self.sent.append(payload)
            return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=9001)
        def close_position(self, ticket):
            return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=ticket)

    expected = Fingerprint(login=123, server="Demo", currency="USD")
    gw = FakeGateway()
    EquityTracker(journal).observe(10000.0)
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    from engine.executor import DemoExecutionBoundary
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=DemoExecutionBoundary(expected, gw))
    connector = DemoConnector(
        gateway=gw, journal=journal, risk_engine=risk, executor=executor,
        state_machine=NS(state="IDLE"), expected_fingerprint=expected)

    view = {"market_open": True, "stale": False,
            "bar_ts": STAMP, "trade_mode": 4,
            "bid": 1.0810, "ask": 1.0812}
    read_history = MagicMock(return_value=make_df())
    evaluate_strategy = MagicMock(return_value=make_signal())
    build_order_intent = MagicMock(return_value=(0.1, "", []))

    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)
    scanner._demo_connector = connector

    with patch("engine.notifications.telegram_service.send_approval_message",
               new=AsyncMock(return_value=True)) as mock_send:
        scanner.run(
            state=make_state(journal),
            journal=journal,
            read_market=lambda symbols: {"symbols": {"EURUSD": view}},
            mode="LIVE",
            read_history=read_history,
            evaluate_strategy=evaluate_strategy,
            build_order_intent=build_order_intent,
            utc_now_epoch=float(BAR_TS),
        )
    assert mock_send.called
    row = journal.query_one(
        "SELECT decision_id FROM signals WHERE symbol='EURUSD' AND status='PENDING'")
    assert row is not None
    # The pending trade was registered under the decision id via the connector.
    from engine.notifications.telegram_service import get_pending_trade
    assert get_pending_trade(row["decision_id"]) is not None


# ---------------------------------------------------------------------------
# Observational Time Machine wiring (auto-execute path)
# ---------------------------------------------------------------------------

class _TMCfg:
    """Minimal stand-in for config_loader.TimemachineSettings."""

    enabled = True
    replays = 2000
    seed = 19
    window = 2
    until = "23:45"
    timeout_seconds = 60.0
    show_in_telegram = True


def test_timemachine_fires_on_auto_execute_and_logs_verdict(tmp_path):
    """End-to-end through the real TM tool: a verdict row lands in the journal.

    Uses the repo's real data/market_bars/ cache (EURUSD M15, which spans
    2026-09-07..2026-11-04). The TM is fired fire-and-forget on the
    auto-execute path; we join the daemon thread to observe its write.
    """
    from engine.scan_cycle import ScanCycle

    journal = Journal(tmp_path / "tm_wiring.db")
    view = {"market_open": True, "stale": False,
            "bar_ts": STAMP, "trade_mode": 4,
            "bid": 1.0810, "ask": 1.0812}
    read_history = MagicMock(return_value=make_df())
    evaluate_strategy = MagicMock(return_value=make_signal())
    build_order_intent = MagicMock(return_value=(0.1, "", []))

    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)
    scanner.timemachine_cfg = _TMCfg()

    with patch("engine.notifications.telegram_service.send_approval_message",
               new=AsyncMock(return_value=True)) as mock_send:
        scanner.run(
            state=make_state(journal),
            journal=journal,
            read_market=lambda symbols: {"symbols": {"EURUSD": view}},
            mode="PAPER",
            read_history=read_history,
            evaluate_strategy=evaluate_strategy,
            build_order_intent=build_order_intent,
            utc_now_epoch=float(BAR_TS),
            auto_execute_on_signal=True,
            auto_execute_max_per_day=10,
            timemachine_cfg=_TMCfg(),
        )

    # No approval prompt is sent on the auto-execute path.
    assert not mock_send.called

    # The order path completed (APPROVE_SIGNAL enqueued) — the TM must not
    # have blocked or broken it.
    cmd = journal.query_one(
        "SELECT command FROM commands WHERE command='APPROVE_SIGNAL' "
        "ORDER BY id DESC LIMIT 1")
    assert cmd is not None

    # Wait for the daemon TM thread to finish (bounded; tool is local+fast).
    import threading
    for t in threading.enumerate():
        if t.name and t.name.startswith("timemachine-"):
            t.join(timeout=120)

    # A verdict (or at least a timemachine event) landed in the journal.
    row = journal.query_one(
        "SELECT message, context_json FROM events "
        "WHERE category='timemachine' ORDER BY id DESC LIMIT 1")
    assert row is not None
    ctx = json.loads(row["context_json"])
    assert ctx.get("kind") in ("timemachine_ok", "timemachine_error")
    if ctx.get("kind") == "timemachine_ok":
        assert ctx.get("symbol") == "EURUSD"
        assert ctx.get("replays") == 2000
        assert ctx.get("verdict")  # human-readable odds verdict


def test_timemachine_disabled_does_not_fire(tmp_path):
    """With timemachine disabled, the auto-execute path runs clean, no TM events."""
    journal = Journal(tmp_path / "tm_disabled.db")
    view = {"market_open": True, "stale": False,
            "bar_ts": STAMP, "trade_mode": 4,
            "bid": 1.0810, "ask": 1.0812}
    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)

    with patch("engine.notifications.telegram_service.send_approval_message",
               new=AsyncMock(return_value=True)):
        scanner.run(
            state=make_state(journal),
            journal=journal,
            read_market=lambda symbols: {"symbols": {"EURUSD": view}},
            mode="PAPER",
            read_history=MagicMock(return_value=make_df()),
            evaluate_strategy=MagicMock(return_value=make_signal()),
            build_order_intent=MagicMock(return_value=(0.1, "", [])),
            utc_now_epoch=float(BAR_TS),
            auto_execute_on_signal=True,
            auto_execute_max_per_day=10,
            timemachine_cfg=None,
        )

    tm_events = journal.query(
        "SELECT COUNT(*) AS n FROM events WHERE category='timemachine'")
    assert tm_events[0]["n"] == 0
    cmd = journal.query_one(
        "SELECT command FROM commands WHERE command='APPROVE_SIGNAL' "
        "ORDER BY id DESC LIMIT 1")
    assert cmd is not None


def test_timemachine_blocking_logs_verdict_from_cache(tmp_path):
    """Prove a real verdict (kind=timemachine_ok) lands in a journal DB.

    Uses the repo's real data/market_bars/EURUSD__M15.json cache with bar
    levels that exist in it (2026-11-03, price ~1.119), so the TM runs a
    genuine 2000-replay Monte Carlo and journals the verdict — proving the
    full observational wiring end to end against actual market data.
    """
    journal = Journal(tmp_path / "tm_verdict.db")
    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)
    scanner.timemachine_cfg = _TMCfg()

    summary = scanner._run_timemachine_blocking(
        journal,
        symbol="EURUSD", direction="BUY",
        entry=1.11910, stop=1.11790, target=1.12150,
        stamp="2026-11-03T10:00:00+00:00",
        decision_id="tm-verdict-test",
    )
    assert summary is not None
    assert summary.get("verdict")

    row = journal.query_one(
        "SELECT message, context_json FROM events "
        "WHERE category='timemachine' ORDER BY id DESC LIMIT 1")
    assert row is not None
    ctx = json.loads(row["context_json"])
    assert ctx.get("kind") == "timemachine_ok"
    assert ctx.get("symbol") == "EURUSD"
    assert ctx.get("replays") == 2000
    # Monte Carlo odds captured in the journal context
    assert {"p_target", "p_stop", "p_neither", "p_green"} <= set(ctx)


def test_timemachine_blocking_fail_open_never_raises(tmp_path):
    """Any plan outcome is fail-open: never raises, always journals a TM event."""
    journal = Journal(tmp_path / "tm_err.db")
    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)
    scanner.timemachine_cfg = _TMCfg()

    # A plan with a wildly off-cache entry still must not raise; the hook
    # either returns a (warned) verdict or None, and always journals.
    summary = scanner._run_timemachine_blocking(
        journal,
        symbol="EURUSD", direction="BUY",
        entry=9.99999, stop=9.99, target=10.01,
        stamp="2026-11-03T10:00:00+00:00",
        decision_id="tm-err-test",
    )
    assert summary is None or isinstance(summary, dict)
    row = journal.query_one(
        "SELECT context_json FROM events "
        "WHERE category='timemachine' ORDER BY id DESC LIMIT 1")
    assert row is not None
    ctx = json.loads(row["context_json"])
    assert ctx.get("kind") in ("timemachine_ok", "timemachine_error")


def test_signal_prices_rounded_to_symbol_digits(tmp_path):
    """Signal rows store SL/TP rounded to the symbol's MT5 digits."""
    journal = Journal(tmp_path / "tm_round.db")
    view = {"market_open": True, "stale": False,
            "bar_ts": STAMP, "trade_mode": 4,
            "bid": 1.0810, "ask": 1.0812}

    class UnroundedSignal(SimpleNamespace):
        direction = "BUY"
        price = 1.0810
        stop_loss = 0.8484400000000001   # 5-digit symbol → 0.84844
        take_profit = 1.0835000000000001  # → 1.08350
        is_actionable = True
        confidence = 80.0
        blocks = []
        strategy_version = "1.0.0"

    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)
    scanner._symbol_digits = {"EURUSD": 5}

    with patch("engine.notifications.telegram_service.send_approval_message",
               new=AsyncMock(return_value=True)):
        scanner.run(
            state=make_state(journal),
            journal=journal,
            read_market=lambda symbols: {"symbols": {"EURUSD": view}},
            mode="PAPER",
            read_history=MagicMock(return_value=make_df()),
            evaluate_strategy=MagicMock(return_value=UnroundedSignal()),
            build_order_intent=MagicMock(return_value=(0.1, "", [])),
            utc_now_epoch=float(BAR_TS),
            auto_execute_on_signal=True,
            auto_execute_max_per_day=10,
            timemachine_cfg=None,
        )
    sig = journal.query_one("SELECT entry_price, stop_loss, take_profit "
                            "FROM signals WHERE symbol='EURUSD' ORDER BY id DESC LIMIT 1")
    assert sig is not None
    assert abs(float(sig["entry_price"]) - 1.0810) < 1e-9
    assert float(sig["stop_loss"]) == 0.84844
    assert float(sig["take_profit"]) == 1.08350


# ---------------------------------------------------------------------------
# Vector-style auto-execute (auto_execute_on_signal)
# ---------------------------------------------------------------------------

def run_cycle_auto(journal, *, connector=None, mode="PAPER", auto=True,
                   max_per_day=10):
    view = {"market_open": True, "stale": False,
            "bar_ts": STAMP, "trade_mode": 4,
            "bid": 1.0810, "ask": 1.0812}
    read_history = MagicMock(return_value=make_df())
    evaluate_strategy = MagicMock(return_value=make_signal())
    build_order_intent = MagicMock(return_value=(0.1, "", []))

    scanner = ScanCycle(symbols=["EURUSD"], interval_seconds=0,
                        broker_offset_seconds=0)
    if connector is not None:
        scanner._demo_connector = connector

    with patch("engine.notifications.telegram_service.send_approval_message",
               new=AsyncMock(return_value=True)) as mock_send:
        scanner.run(
            state=make_state(journal),
            journal=journal,
            read_market=lambda symbols: {"symbols": {"EURUSD": view}},
            mode=mode,
            read_history=read_history,
            evaluate_strategy=evaluate_strategy,
            build_order_intent=build_order_intent,
            utc_now_epoch=float(BAR_TS),
            auto_execute_on_signal=auto,
            auto_execute_max_per_day=max_per_day,
        )
    return mock_send


def test_auto_execute_paper_enqueues_approve_no_prompt(tmp_path):
    journal = Journal(tmp_path / "auto_paper.db")
    mock_send = run_cycle_auto(journal)

    # No prompt is sent — the ask-first step is gone.
    assert not mock_send.called

    # The approval command is enqueued with source=auto_execute.
    row = journal.query_one(
        "SELECT command, params_json FROM commands "
        "WHERE command='APPROVE_SIGNAL' ORDER BY id DESC LIMIT 1")
    assert row is not None
    assert json.loads(row["params_json"])["source"] == "auto_execute"
    ev = journal.query_one(
        "SELECT message FROM events WHERE message='AUTO_EXECUTE_QUEUED' "
        "ORDER BY id DESC LIMIT 1")
    assert ev is not None
    sig = journal.query_one("SELECT status FROM signals WHERE symbol='EURUSD'")
    assert sig is not None
    # Auto-execute decides without a human, so the row leaves PENDING
    # immediately (EXECUTED = machine-decided, awaiting/queued fill).
    assert sig["status"] == "EXECUTED"


class RecordingConnector:
    """Fake connector that records whether it was invoked."""

    def __init__(self):
        self.calls = []

    def stage5_candidate_to_pending(self, **kw):
        self.calls.append("stage5")

    def approve_and_submit(self, trade_id):
        self.calls.append(("approve", trade_id))
        return {"status": "executed"}


def test_auto_execute_cap_blocks_before_connector(tmp_path):
    journal = Journal(tmp_path / "auto_cap.db")
    connector = RecordingConnector()
    run_cycle_auto(journal, connector=connector, mode="LIVE", max_per_day=0)

    assert connector.calls == []
    ev = journal.query_one(
        "SELECT message FROM events "
        "WHERE message='AUTO_EXECUTE_CAP_REACHED' ORDER BY id DESC LIMIT 1")
    assert ev is not None


def test_auto_execute_live_connector_executes_no_prompt(tmp_path):
    from engine.account_guard import Fingerprint
    from engine.demo_connector import DemoConnector
    from engine.equity import EquityTracker
    from engine.executor import DemoExecutionBoundary, LiveExecutor
    from engine.risk import RiskEngine, RiskLimits
    from engine.gateway import OrderOutcome, OrderResult, Resolution
    from engine.notifications.telegram_service import cleanup_pending_trades
    from types import SimpleNamespace as NS

    # The decision_id is deterministic (uuid5 over symbol+bar), so the global
    # in-memory pending-trade cache can leak a trade from an earlier test that
    # used the same signal. Clear it so this test's store is authoritative.
    cleanup_pending_trades()

    class FakeGateway:
        trade_mode = 0
        login = 123
        server = "Demo"
        currency = "USD"
        positions = []
        spread_points = 2
        sent = []
        def account_info(self):
            return NS(login=self.login, server=self.server, currency=self.currency,
                      trade_mode=self.trade_mode, equity=9900.0)
        def symbol_info(self, symbol):
            return NS(point=0.00001, trade_tick_value=1.0, trade_tick_size=0.00001)
        def symbol_info_tick(self, symbol):
            return NS(bid=1.08098, ask=1.0810)
        def positions_get_for_risk(self):
            return self.positions
        def send_order(self, payload):
            self.sent.append(payload)
            return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=9001)
        def close_position(self, ticket):
            return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=ticket)

    journal = Journal(tmp_path / "auto_live.db")
    expected = Fingerprint(login=123, server="Demo", currency="USD")
    gw = FakeGateway()
    EquityTracker(journal).observe(10000.0)
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=DemoExecutionBoundary(expected, gw))
    connector = DemoConnector(
        gateway=gw, journal=journal, risk_engine=risk, executor=executor,
        state_machine=NS(state="IDLE"), expected_fingerprint=expected)

    mock_send = run_cycle_auto(journal, connector=connector, mode="LIVE")

    assert not mock_send.called          # no ask-first prompt
    assert len(gw.sent) == 1             # the trade was placed
    assert gw.sent[0]["type"] == "BUY"
    ev = journal.query_one(
        "SELECT message FROM events "
        "WHERE message='AUTO_EXECUTE_EXECUTED' ORDER BY id DESC LIMIT 1")
    assert ev is not None
