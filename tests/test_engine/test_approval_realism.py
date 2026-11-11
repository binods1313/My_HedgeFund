import asyncio
from types import SimpleNamespace

import pytest

from engine.approval_flow import ApprovalFlow
from engine.approval_risk import broker_account_state
from engine.config import RiskLimits as ConfigRiskLimits
from engine.equity import EquityTracker
from engine.executor import ExecutionRejected, PaperExecutor, RiskApproval
from engine.journal import Journal
from engine.risk import RiskConfigError, RiskEngine


def test_executor_rejects_unbound_fabricated_risk_approval():
    executor = PaperExecutor(
        tick_provider=lambda symbol: SimpleNamespace(bid=1.1, ask=1.1001))
    request = executor.prepare_order("EURUSD", "BUY", 0.01, 1.09)
    with pytest.raises(ExecutionRejected):
        executor.submit(request, RiskApproval(approved=True, decision_id="forged"))


def test_signal_rejects_unavailable_broker_account_before_risk(tmp_path):
    class RecordingRisk(RiskEngine):
        def __init__(self):
            super().__init__()
            self.called = False

        def evaluate(self, intent, account):
            self.called = True
            return super().evaluate(intent, account)

    risk = RecordingRisk()
    journal = Journal(tmp_path / "missing-account.db")
    EquityTracker(journal).observe(100000)
    gateway = SimpleNamespace(
        symbol_info=lambda symbol: SimpleNamespace(point=0.00001),
        symbol_info_tick=lambda symbol: SimpleNamespace(bid=1.1, ask=1.1001),
        account_info=lambda: None,
    )
    flow = ApprovalFlow(
        journal=journal, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=risk, llm_client=None, executor=None, gateway=gateway,
        config=SimpleNamespace(risk=ConfigRiskLimits()),
    )
    flow._telegram_initialized = True
    result = asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1, stop_loss=1.09,
        take_profit=1.11, lot_size=0.01, rationale="test",
    ))
    assert result in ("blocked", "rejected")
    assert not risk.called


def test_broker_account_state_counts_all_positions_and_loads_specs(tmp_path):
    journal = Journal(tmp_path / "approval.db")
    EquityTracker(journal).observe(10000)
    position = {
        "symbol": "EURUSD", "volume": 0.1, "price_open": 1.1,
        "sl": 1.09, "magic": 42,
    }
    gateway = SimpleNamespace(
        account_info=lambda: SimpleNamespace(equity=9900),
        positions_get_for_risk=lambda: [position],
        symbol_info=lambda symbol: SimpleNamespace(
            trade_tick_value=1.0, trade_tick_size=0.00001),
    )
    risk = RiskEngine()
    account = broker_account_state(gateway, journal, risk, "EURUSD")
    assert account.equity == 9900
    assert account.start_of_day_equity == 10000
    assert account.open_trades_per_symbol == {"EURUSD": 1}
    assert account.unprotected_positions == 1
    assert risk._spec_for("EURUSD")["trade_tick_size"] == 0.00001


def test_broker_account_state_rejects_missing_baselines(tmp_path):
    journal = Journal(tmp_path / "approval.db")
    gateway = SimpleNamespace(account_info=lambda: SimpleNamespace(equity=9900))
    with pytest.raises(RiskConfigError, match="baselines"):
        broker_account_state(gateway, journal, RiskEngine(), "EURUSD")


def test_broker_account_state_rejects_unavailable_positions(tmp_path):
    journal = Journal(tmp_path / "unavailable-positions.db")
    EquityTracker(journal).observe(10000)
    gateway = SimpleNamespace(
        account_info=lambda: SimpleNamespace(equity=10000),
        positions_get_for_risk=lambda: None,
    )
    with pytest.raises(RiskConfigError, match="positions"):
        broker_account_state(gateway, journal, RiskEngine(), "EURUSD")


def test_fingerprint_requires_entry_and_binds_every_order_field():
    from dataclasses import replace
    from engine.executor import OrderRequest, order_fingerprint

    request = OrderRequest("EURUSD", "BUY", 0.1, 1.09, 1.12, entry=1.1)
    original = order_fingerprint(request)
    for changed in (
        replace(request, symbol="GBPUSD"),
        replace(request, side="SELL"),
        replace(request, volume=0.2),
        replace(request, entry=1.1001),
        replace(request, sl=1.08),
        replace(request, tp=1.13),
        replace(request, strategy_version="2.0.0"),
    ):
        assert order_fingerprint(changed) != original
    with pytest.raises(ExecutionRejected, match="entry"):
        order_fingerprint(replace(request, entry=None))


def test_approval_token_requires_matching_approved_risk_decision_and_is_single_use(tmp_path):
    from engine.executor import OrderRequest, order_fingerprint
    from engine.journal import ApprovalTokenError

    journal = Journal(tmp_path / "tokens.db")
    request = OrderRequest("EURUSD", "BUY", 0.1, 1.09, 1.12, entry=1.1)
    fingerprint = order_fingerprint(request)
    denied = journal.record_risk_decision("EURUSD", False, ["denied"])
    with pytest.raises(ApprovalTokenError):
        journal.issue_human_approval(denied, fingerprint)
    with pytest.raises(ApprovalTokenError):
        journal.issue_human_approval(99999, fingerprint)
    approved = journal.record_risk_decision(
        "EURUSD", True, [], order_fingerprint=fingerprint)
    with pytest.raises(ApprovalTokenError):
        journal.issue_human_approval(approved, "mismatched")
    approval_ref = journal.issue_human_approval(approved, fingerprint)
    journal.consume_human_approval(approval_ref, approved, fingerprint)
    with pytest.raises(ApprovalTokenError):
        journal.consume_human_approval(approval_ref, approved, fingerprint)


def test_approval_reference_is_process_local_and_not_persisted(tmp_path):
    from dataclasses import replace
    from engine.executor import OrderRequest, order_fingerprint
    from engine.journal import ApprovalTokenError, HumanApprovalToken

    journal = Journal(tmp_path / "references.db")
    fingerprint = order_fingerprint(
        OrderRequest("EURUSD", "BUY", 0.1, 1.09, 1.12, entry=1.1))
    decision_id = journal.record_risk_decision(
        "EURUSD", True, [], order_fingerprint=fingerprint)
    approval = journal.issue_human_approval(decision_id, fingerprint)
    assert isinstance(approval, HumanApprovalToken)
    columns = {row["name"] for row in journal.query("PRAGMA table_info(human_approvals)")}
    assert "token" not in columns
    with pytest.raises(ApprovalTokenError):
        journal.consume_human_approval(replace(approval), decision_id, fingerprint)
    journal.consume_human_approval(approval, decision_id, fingerprint)
    renewed = journal.issue_human_approval(decision_id, fingerprint)
    with pytest.raises(ApprovalTokenError):
        journal.consume_human_approval(approval, decision_id, fingerprint)
    journal.consume_human_approval(renewed, decision_id, fingerprint)


def _approved_order(tmp_path):
    from engine.executor import order_fingerprint

    journal = Journal(tmp_path / "order.db")
    EquityTracker(journal).observe(100000)
    tick = SimpleNamespace(bid=1.1, ask=1.1001)
    gateway = SimpleNamespace(
        account_info=lambda: SimpleNamespace(equity=100000),
        positions_get_for_risk=lambda: [],
        symbol_info=lambda symbol: SimpleNamespace(
            trade_tick_value=1.0, trade_tick_size=0.00001, point=0.00001),
        symbol_info_tick=lambda symbol: tick,
    )
    risk = RiskEngine(journal=journal)
    executor = PaperExecutor(journal=journal, tick_provider=gateway.symbol_info_tick)
    request = executor.prepare_order("EURUSD", "BUY", 0.01, 1.09, 1.12)
    decision, decision_id = risk.evaluate_approval(request, gateway)
    assert decision.approved
    fingerprint = order_fingerprint(request)
    approval_ref = journal.issue_human_approval(decision_id, fingerprint)
    approval = RiskApproval(
        approved=True, decision_id=str(decision_id), fingerprint=fingerprint,
        approval_ref=approval_ref,
    )
    return journal, gateway, executor, request, approval


def test_bound_approval_executes_only_once(tmp_path):
    journal, _, executor, request, approval = _approved_order(tmp_path)
    assert executor.submit(request, approval).ok
    with pytest.raises(ExecutionRejected, match="consumed"):
        executor.submit(request, approval)
    assert len(journal.positions()) == 1


def test_changed_order_consumes_token_and_refuses_retry(tmp_path):
    from dataclasses import replace

    journal, _, executor, request, approval = _approved_order(tmp_path)
    with pytest.raises(ExecutionRejected, match="fingerprint"):
        executor.submit(replace(request, volume=0.02), approval)
    with pytest.raises(ExecutionRejected, match="consumed"):
        executor.submit(request, approval)
    assert journal.positions() == []


def test_changed_dispatch_quote_consumes_token_and_refuses_retry(tmp_path):
    journal, _, executor, request, approval = _approved_order(tmp_path)
    executor.tick_provider = lambda symbol: SimpleNamespace(bid=1.1, ask=1.1002)
    with pytest.raises(ExecutionRejected, match="entry changed"):
        executor.submit(request, approval)
    with pytest.raises(ExecutionRejected, match="consumed"):
        executor.submit(request, approval)
    assert journal.positions() == []


def test_failed_journal_write_consumes_token_and_refuses_retry(tmp_path):
    import sqlite3

    journal, _, executor, request, approval = _approved_order(tmp_path)
    journal.execute(
        "CREATE TRIGGER fail_trade BEFORE INSERT ON trades "
        "BEGIN SELECT RAISE(ABORT, 'trade insert failed'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="trade insert failed"):
        executor.submit(request, approval)
    with pytest.raises(ExecutionRejected, match="consumed"):
        executor.submit(request, approval)
    assert journal.positions() == []


def test_failed_token_consumption_cannot_be_retried(tmp_path):
    import sqlite3

    journal, _, executor, request, approval = _approved_order(tmp_path)
    journal.execute(
        "CREATE TRIGGER fail_consume BEFORE UPDATE ON human_approvals "
        "BEGIN SELECT RAISE(ABORT, 'consume failed'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="consume failed"):
        executor.submit(request, approval)
    journal.execute("DROP TRIGGER fail_consume")
    with pytest.raises(ExecutionRejected):
        executor.submit(request, approval)
    assert journal.positions() == []


def test_approval_token_does_not_survive_engine_restart(tmp_path, monkeypatch):
    from engine import journal as journal_module

    journal, _, executor, request, approval = _approved_order(tmp_path)
    monkeypatch.setattr(journal_module, "_APPROVAL_PROCESS_NONCE", "new-process")
    with pytest.raises(ExecutionRejected, match="engine process"):
        executor.submit(request, approval)
    assert journal.positions() == []


def test_concurrent_dispatch_consumes_one_token_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    journal, _, executor, request, approval = _approved_order(tmp_path)

    def dispatch():
        try:
            return executor.submit(request, approval).ok
        except ExecutionRejected:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: dispatch(), range(2)))
    assert sorted(results) == [False, True]
    assert len(journal.positions()) == 1


def test_fake_live_broker_rejection_requires_new_human_approval(tmp_path):
    from engine.account_guard import Fingerprint
    from engine.executor import DemoExecutionBoundary, LiveExecutor
    from engine.gateway import OrderOutcome, OrderResult, Resolution

    journal, gateway, _, request, approval = _approved_order(tmp_path)
    calls = []

    def reject(payload):
        calls.append(payload)
        return OrderResult(OrderOutcome.NOT_EXECUTED, Resolution.RETRY_SAFE,
                           comment="rejected")

    gateway.send_order = reject
    gateway.account_info = lambda: SimpleNamespace(
        login=123, server="Demo", currency="USD", trade_mode=0)
    boundary = DemoExecutionBoundary(
        Fingerprint(login=123, server="Demo", currency="USD"), gateway)
    executor = LiveExecutor(journal=journal, gateway=gateway, live_confirmed=True,
                            demo_boundary=boundary)
    assert not executor.submit(request, approval).ok
    with pytest.raises(ExecutionRejected):
        executor.submit(request, approval)
    assert len(calls) == 1
    assert journal.positions() == []


def test_telegram_exact_order_approval_is_journal_bound(tmp_path, monkeypatch):
    from engine.llm_client import Validation, Verdict
    from engine.notifications import telegram_service as telegram

    journal, gateway, executor, _, _ = _approved_order(tmp_path)
    monkeypatch.setattr(telegram, "_pending_trades", {})

    async def sent(*args):
        return True

    monkeypatch.setattr("engine.approval_flow.send_approval_message", sent)
    flow = ApprovalFlow(
        journal=journal, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=RiskEngine(journal=journal),
        llm_client=SimpleNamespace(validate_trade=lambda snapshot: Validation(
            verdict=Verdict.APPROVE, confidence_adjust=0.0, rationale="test")),
        executor=executor, gateway=gateway,
        config=SimpleNamespace(risk=ConfigRiskLimits()),
    )
    flow._telegram_initialized = True
    assert asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1001, stop_loss=1.09,
        take_profit=1.12, lot_size=0.01, rationale="test")) == "pending_approval"
    trade = next(iter(telegram._pending_trades.values()))
    message = telegram._build_approval_message(trade)
    assert "Volume:" in message
    assert asyncio.run(flow.process_yes(trade.trade_id)) == "executed"
    assert asyncio.run(flow.process_yes(trade.trade_id)) == "already_processed"
    row = journal.query_one(
        "SELECT h.consumed_at, r.approved, r.order_fingerprint "
        "FROM human_approvals h JOIN risk_decisions r ON r.id=h.risk_decision_id "
        "WHERE h.risk_decision_id=?", (trade.risk_decision_id,))
    assert row["approved"] == 1
    assert row["order_fingerprint"] == trade.fingerprint
    assert row["consumed_at"] is not None
