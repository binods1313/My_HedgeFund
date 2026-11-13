import asyncio
from types import SimpleNamespace

import pytest

from engine.approval_flow import ApprovalFlow
from engine.config import RiskLimits as ConfigRiskLimits
from engine.executor import LiveExecutor, PaperExecutor
from engine.journal import Journal
from engine.llm_client import Validation, Verdict
from engine.notifications import telegram_service as telegram
from engine.risk import RiskEngine


@pytest.mark.parametrize("mode", ["PAPER", "LIVE"])
def test_missing_gateway_at_signal_and_yes(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(telegram, "_pending_trades", {})

    async def sent(*args):
        return True

    monkeypatch.setattr("engine.approval_flow.send_approval_message", sent)
    journal = Journal(tmp_path / "offline.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = (
        PaperExecutor(journal=journal, paper_specs=specs, starting_balance=10000)
        if mode == "PAPER" else
        LiveExecutor(journal=journal, live_confirmed=True)
    )
    risk = RiskEngine(journal=journal)
    flow = ApprovalFlow(
        journal=journal, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=risk, llm_client=SimpleNamespace(validate_trade=lambda _: Validation(
            verdict=Verdict.APPROVE, confidence_adjust=0.0, rationale="test")),
        executor=executor, gateway=None,
        config=SimpleNamespace(mode=mode, risk=ConfigRiskLimits(
            default_max_spread_points=12)),
    )
    flow._telegram_initialized = True
    result = asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1, stop_loss=1.099,
        take_profit=1.11, lot_size=0.01, rationale="test"))
    if mode == "LIVE":
        assert result == "blocked"
        assert telegram.pending_trade_count() == 0
    else:
        assert result == "pending_approval"
        trade = next(iter(telegram._pending_trades.values()))
        assert flow.process_yes(trade.trade_id) == "executed"
        assert journal.query_one("SELECT COUNT(*) AS n FROM positions")["n"] == 1
        assert journal.query_one(
            "SELECT paper_only FROM equity_snapshots ORDER BY id DESC")["paper_only"] == 1


def test_live_yes_with_missing_gateway_fails_closed(tmp_path, monkeypatch):
    from engine.executor import OrderRequest, order_fingerprint

    monkeypatch.setattr(telegram, "_pending_trades", {})
    journal = Journal(tmp_path / "live.db")
    executor = LiveExecutor(journal=journal, live_confirmed=True)
    request = OrderRequest("EURUSD", "BUY", 0.01, 1.09, 1.11, entry=1.1)
    fingerprint = order_fingerprint(request)
    decision_id = journal.record_risk_decision(
        "EURUSD", True, [], order_fingerprint=fingerprint)
    trade = telegram.PendingTrade(
        trade_id="live", symbol="EURUSD", direction="BUY", entry=1.1,
        stop_loss=1.09, take_profit=1.11, lot_size=0.01, confidence=80,
        rationale="test", risk_decision_id=decision_id, fingerprint=fingerprint,
    )
    telegram.store_pending_trade(trade)
    result = telegram.process_yes_approval(
        "live", executor, journal=journal, gateway=None,
        risk_engine=RiskEngine(journal=journal))
    assert result == "executor_error"
    assert journal.query_one("SELECT COUNT(*) AS n FROM human_approvals")["n"] == 0


def test_offline_paper_equity_uses_instrument_value_and_separate_snapshots(tmp_path):
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper-equity.db")
    journal.snapshot_equity(999999)
    executor = PaperExecutor(
        journal=journal,
        paper_specs={"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}},
        starting_balance=10000,
    )
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    fill = executor.submit(request, bound_approval(journal, request))
    assert fill.ok
    position = executor._positions[fill.ticket]
    position["price_current"] = 1.101
    journal.upsert_position(**position)
    result = executor.close(fill.ticket)
    assert result.ok
    latest = journal.query_one(
        "SELECT equity, balance, paper_only FROM equity_snapshots ORDER BY id DESC")
    assert latest["paper_only"] == 1
    assert latest["balance"] == pytest.approx(10010)
    assert latest["equity"] == pytest.approx(10010)
