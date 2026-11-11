import asyncio
from types import SimpleNamespace

import pytest

from engine.approval_flow import ApprovalFlow
from engine.config import RiskLimits
from engine.executor import PaperExecutor
from engine.journal import Journal
from engine.llm_client import Validation, Verdict
from engine.notifications import telegram_service
from engine.risk import RiskEngine


def test_offline_paper_approval_and_equity(tmp_path, monkeypatch):
    async def send(*args):
        return True

    monkeypatch.setattr(telegram_service, "_pending_trades", {})
    monkeypatch.setattr("engine.approval_flow.send_approval_message", send)
    journal = Journal(tmp_path / "paper.db")
    journal.snapshot_equity(999999)
    executor = PaperExecutor(
        journal=journal, starting_balance=10000,
        paper_specs={"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}},
    )
    risk = RiskEngine(journal=journal)
    spreads = []
    evaluate = risk.evaluate

    def record_spread(intent, account):
        spreads.append(intent.spread_points)
        return evaluate(intent, account)

    monkeypatch.setattr(risk, "evaluate", record_spread)
    flow = ApprovalFlow(
        journal=journal, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=risk, llm_client=SimpleNamespace(validate_trade=lambda _: Validation(
            verdict=Verdict.APPROVE, confidence_adjust=0.0, rationale="test")),
        executor=executor, gateway=None,
        config=SimpleNamespace(mode="PAPER", risk=RiskLimits(default_max_spread_points=12)),
    )
    flow._telegram_initialized = True
    result = asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1, stop_loss=1.099,
        take_profit=1.11, lot_size=0.1, rationale="test"))
    assert result == "pending_approval"
    trade = next(iter(telegram_service._pending_trades.values()))
    assert asyncio.run(flow.process_yes(trade.trade_id)) == "executed"
    assert spreads == [12, 12]
    row = journal.query_one(
        "SELECT equity, balance, paper_only FROM equity_snapshots ORDER BY id DESC")
    assert row["paper_only"] == 1
    assert row["balance"] == pytest.approx(10000)
    assert row["equity"] == pytest.approx(10000)
    journal.close()


@pytest.mark.parametrize("side,entry,mark", [
    ("BUY", 1.1, 1.101),
    ("SELL", 1.1, 1.099),
])
def test_offline_close_records_tick_scaled_profit_and_survives_restart(
        tmp_path, side, entry, mark):
    from test_engine.approval_support import bound_approval

    path = tmp_path / "paper.db"
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    journal = Journal(path)
    executor = PaperExecutor(journal=journal, starting_balance=10000, paper_specs=specs)
    request = executor.prepare_order(
        "EURUSD", side, 0.1, 1.09 if side == "BUY" else 1.11, entry=entry)
    fill = executor.submit(request, bound_approval(journal, request))
    position = executor._positions[fill.ticket]
    position["price_current"] = mark
    journal.upsert_position(
        ticket=fill.ticket, symbol="EURUSD", side=side, volume=0.1,
        price_open=entry, price_current=mark, sl=request.sl, tp=None,
        profit=10, magic=request.magic)
    assert executor.close(fill.ticket).ok
    journal.close()
    journal = Journal(path)
    executor = PaperExecutor(journal=journal, starting_balance=10000, paper_specs=specs)
    _, equity, positions, _ = executor.paper_account.observe()
    assert equity == pytest.approx(10010)
    assert positions == []
    assert journal.query_one(
        "SELECT paper_realized_pnl FROM trades WHERE ticket=?", (fill.ticket,)
    )["paper_realized_pnl"] == pytest.approx(10)
    journal.close()


def test_offline_configuration_requires_specs(tmp_path):
    from engine.risk import RiskConfigError

    journal = Journal(tmp_path / "paper.db")
    with pytest.raises(RiskConfigError):
        PaperExecutor(journal=journal, paper_specs={}, starting_balance=10000)
    journal.close()


def test_offline_engine_config_requires_all_scan_symbol_specs(tmp_path):
    from engine.config import load_engine_config

    path = tmp_path / "offline.yaml"
    path.write_text(
        "mode: PAPER\npaper:\n  offline: true\n"
        "symbols:\n  whitelist:\n    forex: [EURUSD]\n",
        encoding="utf-8")
    with pytest.raises(ValueError, match="specification"):
        load_engine_config(root=tmp_path, config_path=path)


def test_offline_engine_starts_and_runs_without_credentials_or_gateway(tmp_path, monkeypatch):
    import engine.__main__ as main

    def forbidden(*args, **kwargs):
        raise AssertionError("offline PAPER must not access the terminal")

    async def no_telegram(*args):
        return False

    monkeypatch.setattr(main, "read_mt5_credentials", forbidden)
    monkeypatch.setattr(main, "Gateway", forbidden)
    monkeypatch.setattr(main, "init_telegram", no_telegram)
    path = tmp_path / "offline.yaml"
    path.write_text(
        "mode: PAPER\npaper:\n  offline: true\n  starting_balance: 10000\n"
        "  symbol_specs:\n    EURUSD:\n"
        "      trade_tick_value: 1.0\n      trade_tick_size: 0.00001\n"
        "symbols:\n  whitelist:\n    forex: [EURUSD]\n",
        encoding="utf-8")
    engine = main.build_engine(
        root=tmp_path, config_path=path, journal_path=tmp_path / "paper.db")
    try:
        assert engine.gateway is None
        engine.run_once()
        assert engine.executor.paper_account is not None
    finally:
        engine.shutdown()


def test_offline_signal_approval_is_explicitly_a_simulated_entry(tmp_path):
    from engine.signal_approval import ApprovalContext, handle_approve
    from tests.test_engine.test_signal_approval import _pending

    journal = Journal(tmp_path / "paper.db")
    _pending(journal, sl=1.099)
    executor = PaperExecutor(
        journal=journal, starting_balance=10000,
        paper_specs={"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}})
    risk = RiskEngine(journal=journal)
    ctx = ApprovalContext(
        journal=journal, mode="PAPER", state="IDLE", account_ok=True,
        account=None, risk=risk, executor=executor, gateway=None,
        tick_provider=lambda symbol: None, market_view=lambda symbol: {})
    outcome = handle_approve(ctx, {"decision_id": "dec-1"})
    assert outcome.ok, outcome.reason
    assert journal.query_one("SELECT entry_price FROM trades")["entry_price"] == 1.1
    assert journal.query_one(
        "SELECT id FROM events WHERE message LIKE '%market-open and drift%'")
    journal.close()


def test_offline_account_refuses_changed_open_position_tick_spec(tmp_path):
    from engine.risk import RiskConfigError
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(journal=journal, paper_specs=specs)
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    assert executor.submit(request, bound_approval(journal, request)).ok
    changed = {"EURUSD": {"trade_tick_value": 2.0, "trade_tick_size": 0.00001}}
    with pytest.raises(RiskConfigError, match="specification"):
        PaperExecutor(journal=journal, paper_specs=changed)
    journal.close()


def test_offline_close_rolls_back_position_and_equity_if_trade_update_fails(tmp_path):
    import sqlite3
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(journal=journal, paper_specs=specs)
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    ticket = executor.submit(request, bound_approval(journal, request)).ticket
    before = journal.query_one("SELECT COUNT(*) AS n FROM equity_snapshots")["n"]
    journal.execute(
        "CREATE TRIGGER reject_paper_close BEFORE UPDATE ON trades "
        "BEGIN SELECT RAISE(ABORT, 'close failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match="close failed"):
        executor.close(ticket)
    assert ticket in executor._positions
    assert journal.query_one("SELECT COUNT(*) AS n FROM positions")["n"] == 1
    assert journal.query_one("SELECT status FROM trades")["status"] == "OPEN"
    assert journal.query_one("SELECT COUNT(*) AS n FROM equity_snapshots")["n"] == before
    journal.close()


def test_offline_open_rolls_back_on_snapshot_failure(tmp_path):
    import sqlite3
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(journal=journal, paper_specs=specs)
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    approval = bound_approval(journal, request)
    journal.execute(
        "CREATE TRIGGER reject_paper_snapshot BEFORE INSERT ON equity_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'snapshot failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match="snapshot failed"):
        executor.submit(request, approval)
    assert not executor.positions()
    assert journal.query_one("SELECT COUNT(*) AS n FROM positions")["n"] == 0
    assert journal.query_one("SELECT COUNT(*) AS n FROM trades")["n"] == 0
    assert journal.query_one("SELECT COUNT(*) AS n FROM paper_equity_baselines")["n"] == 0
    journal.close()


def test_offline_risk_uses_paper_baselines_and_position_cap(tmp_path):
    from engine.risk import RiskLimits as EngineRiskLimits
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    journal.snapshot_equity(999999)
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(journal=journal, paper_specs=specs)
    risk = RiskEngine(journal=journal, limits=EngineRiskLimits(max_open_trades_per_symbol=1))
    request = executor.prepare_order("EURUSD", "BUY", 0.01, 1.099, entry=1.1)
    first, _ = risk.evaluate_approval(request, None, executor=executor)
    assert first.approved
    assert executor.submit(request, bound_approval(journal, request)).ok
    second, _ = risk.evaluate_approval(request, None, executor=executor)
    assert not second.approved
    assert any("symbol" in reason.lower() for reason in second.violations)
    baseline = journal.query_one("SELECT * FROM paper_equity_baselines")
    assert baseline["start_of_day_equity"] == 10000
    assert journal.query_one(
        "SELECT paper_only FROM equity_snapshots ORDER BY id DESC")["paper_only"] == 1
    journal.close()


def test_offline_mark_to_market_updates_snapshot_in_account_currency(tmp_path):
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(
        journal=journal, paper_specs=specs,
        tick_provider=lambda symbol: SimpleNamespace(bid=1.101, ask=1.1011))
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    ticket = executor.submit(request, bound_approval(journal, request)).ticket
    executor.on_tick("EURUSD")
    assert journal.query_one(
        "SELECT profit FROM positions WHERE ticket=?", (ticket,))["profit"] == pytest.approx(10)
    snapshot = journal.query_one(
        "SELECT equity, balance, paper_only FROM equity_snapshots ORDER BY id DESC")
    assert snapshot["equity"] == pytest.approx(10010)
    assert snapshot["balance"] == pytest.approx(10000)
    assert snapshot["paper_only"] == 1
    journal.close()


def test_offline_stop_close_uses_new_mark_not_entry(tmp_path):
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(
        journal=journal, paper_specs=specs,
        tick_provider=lambda symbol: SimpleNamespace(bid=1.09, ask=1.0901))
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    ticket = executor.submit(request, bound_approval(journal, request)).ticket
    assert executor.on_tick("EURUSD")[0]["result"].ok
    trade = journal.query_one(
        "SELECT exit_price, paper_realized_pnl FROM trades WHERE ticket=?", (ticket,))
    assert trade["exit_price"] == pytest.approx(1.09)
    assert trade["paper_realized_pnl"] == pytest.approx(-100)
    journal.close()


def test_offline_account_refuses_case_duplicate_specs(tmp_path):
    from engine.risk import RiskConfigError

    journal = Journal(tmp_path / "paper.db")
    spec = {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}
    with pytest.raises(RiskConfigError, match="duplicate"):
        PaperExecutor(journal=journal, paper_specs={"EURUSD": spec, "eurusd": spec})
    assert journal.query_one("SELECT COUNT(*) AS n FROM paper_account")["n"] == 0
    journal.close()


def test_live_approval_without_gateway_fails_closed(tmp_path, monkeypatch):
    from engine.executor import OrderRequest, order_fingerprint

    journal = Journal(tmp_path / "live.db")
    risk = RiskEngine(journal=journal)
    calls = []
    executor = SimpleNamespace(mode="LIVE", submit=lambda *args: calls.append(args))
    flow = ApprovalFlow(
        journal=journal, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=risk, llm_client=None, executor=executor, gateway=None,
        config=SimpleNamespace(mode="LIVE", risk=RiskLimits()))
    flow._telegram_initialized = True
    assert asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1, stop_loss=1.09,
        take_profit=1.11, lot_size=0.01, rationale="test")) == "blocked"
    monkeypatch.setattr(telegram_service, "_pending_trades", {})
    request = OrderRequest("EURUSD", "BUY", 0.01, 1.09, 1.11, entry=1.1)
    fingerprint = order_fingerprint(request)
    decision_id = journal.record_risk_decision("EURUSD", True, [], order_fingerprint=fingerprint)
    trade = telegram_service.PendingTrade(
        trade_id="missing-gateway", symbol="EURUSD", direction="BUY",
        entry=1.1, stop_loss=1.09, take_profit=1.11, lot_size=0.01,
        confidence=80, rationale="test", risk_decision_id=decision_id,
        fingerprint=fingerprint)
    telegram_service.store_pending_trade(trade)
    assert asyncio.run(telegram_service.process_yes_approval(
        trade.trade_id, executor, journal=journal, gateway=None, risk_engine=risk)) != "executed"
    assert calls == []
    journal.close()


def test_offline_engine_command_approval_after_restart(tmp_path, monkeypatch):
    import engine.__main__ as main
    from engine.commands import COMMAND_APPROVE_SIGNAL
    from engine.state import STATE_IDLE
    from tests.test_engine.test_signal_approval import _pending

    async def no_telegram(*args):
        return False

    monkeypatch.setattr(main, "init_telegram", no_telegram)
    path = tmp_path / "offline.yaml"
    path.write_text(
        "mode: PAPER\npaper:\n  offline: true\n"
        "  symbol_specs:\n    EURUSD:\n"
        "      trade_tick_value: 1.0\n      trade_tick_size: 0.00001\n"
        "symbols:\n  whitelist:\n    forex: [EURUSD]\n", encoding="utf-8")
    db = tmp_path / "paper.db"
    engine = main.build_engine(root=tmp_path, config_path=path, journal_path=db)
    engine.state.transition(STATE_IDLE, "ENABLE_AI")
    _pending(engine.journal, sl=1.099)
    engine.shutdown()
    engine = main.build_engine(root=tmp_path, config_path=path, journal_path=db)
    try:
        assert engine.state.state == STATE_IDLE
        command = engine.journal.enqueue_command(
            COMMAND_APPROVE_SIGNAL, {"decision_id": "dec-1"})
        engine.run_once()
        row = engine.journal.query_one(
            "SELECT status, reason FROM commands WHERE id=?", (command,))
        assert row["status"] == "DONE", row["reason"]
        assert engine.journal.query_one("SELECT COUNT(*) AS n FROM positions")["n"] == 1
    finally:
        engine.shutdown()


def test_offline_loss_can_close_with_negative_equity_but_blocks_new_orders(tmp_path):
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "paper.db")
    specs = {"EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001}}
    executor = PaperExecutor(journal=journal, paper_specs=specs)
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 0.05, entry=1.1)
    ticket = executor.submit(request, bound_approval(journal, request)).ticket
    journal.execute("UPDATE positions SET price_current=? WHERE ticket=?", (0.05, ticket))
    assert executor.close(ticket).ok
    snapshot = journal.query_one("SELECT equity FROM equity_snapshots ORDER BY id DESC")
    assert snapshot["equity"] == pytest.approx(-500)
    risk = RiskEngine(journal=journal)
    decision, _ = risk.evaluate_approval(request, None, executor=executor)
    assert not decision.approved
    assert any("equity" in reason.lower() for reason in decision.violations)
    journal.close()
