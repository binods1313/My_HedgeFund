import json
import sqlite3
from types import SimpleNamespace

import pytest

from engine.account_guard import Fingerprint
from engine.executor import DemoExecutionBoundary, ExecutionRejected, LiveExecutor
from engine.gateway import OrderOutcome, OrderResult, Resolution
from engine.journal import Journal
from test_engine.approval_support import bound_approval


class FakeGateway:
    def __init__(self):
        self.sent = []
        self.closed = []

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1.1, ask=1.1001)

    def account_info(self):
        return SimpleNamespace(login=123, server="Demo", currency="USD", trade_mode=0)

    def send_order(self, payload):
        self.sent.append(payload)
        return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=123)

    def close_position(self, ticket):
        self.closed.append(ticket)
        return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=ticket)


@pytest.fixture
def journal(tmp_path):
    db = Journal(tmp_path / "engine.db")
    yield db
    db.close()


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def executor(journal, gateway):
    boundary = DemoExecutionBoundary(
        Fingerprint(login=123, server="Demo", currency="USD"), gateway)
    return LiveExecutor(journal=journal, gateway=gateway, live_confirmed=True,
                        demo_boundary=boundary)


def submit(executor):
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09)
    return executor.submit(
        request, bound_approval(executor.journal, request, "risk-decision-123")
    )


def test_live_submit_rolls_back_position_when_trade_insert_fails(journal, executor, gateway):
    journal.execute(
        "CREATE TRIGGER fail_trade BEFORE INSERT ON trades "
        "BEGIN SELECT RAISE(ABORT, 'trade insert failed'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="trade insert failed"):
        submit(executor)

    assert len(gateway.sent) == 1
    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT * FROM events") == []


def test_live_submit_rolls_back_rows_when_decision_event_fails(journal, executor, gateway):
    journal.execute(
        "CREATE TRIGGER fail_event BEFORE INSERT ON events "
        "BEGIN SELECT RAISE(ABORT, 'event insert failed'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="event insert failed"):
        submit(executor)

    assert len(gateway.sent) == 1
    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT * FROM events") == []


def test_live_submit_commits_position_trade_and_decision_link(journal, executor):
    result = submit(executor)

    assert result.ok
    assert [row["ticket"] for row in journal.positions()] == [result.ticket]
    trades = journal.query("SELECT * FROM trades")
    assert len(trades) == 1
    assert trades[0]["ticket"] == result.ticket
    assert trades[0]["broker"] == "MT5"
    assert trades[0]["status"] == "OPEN"
    events = journal.query("SELECT * FROM events ORDER BY id")
    assert events
    assert all(
        json.loads(event["context_json"])["decision_id"] == "risk-decision-123"
        for event in events
    )


def test_live_submit_broker_rejection_writes_no_fill(journal, executor, gateway):
    gateway.send_order = lambda payload: OrderResult(
        OrderOutcome.NOT_EXECUTED, Resolution.RETRY_SAFE, comment="rejected"
    )

    result = submit(executor)

    assert not result.ok
    assert result.status == "REJECTED"
    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT * FROM events") == []


def test_live_submit_without_journal_is_refused(gateway):
    from engine.executor import RiskApproval

    executor = LiveExecutor(gateway=gateway, live_confirmed=True)
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09)
    with pytest.raises(ExecutionRejected, match="journal"):
        executor.submit(request, RiskApproval(approved=True))
    assert gateway.sent == []


def test_live_close_rolls_back_position_when_trade_update_fails(journal, executor, gateway):
    journal.upsert_position(
        ticket=123, symbol="EURUSD", side="BUY", volume=0.1,
        price_open=1.1001, sl=1.09,
    )
    journal.execute(
        "INSERT INTO trades (ticket, symbol, side, volume, status, ts, updated_at) "
        "VALUES (123, 'EURUSD', 'BUY', 0.1, 'OPEN', 'now', 'now')"
    )
    journal.execute(
        "CREATE TRIGGER fail_trade_update BEFORE UPDATE ON trades "
        "BEGIN SELECT RAISE(ABORT, 'trade update failed'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="trade update failed"):
        executor.close(123)

    assert gateway.closed == [123]
    assert [row["ticket"] for row in journal.positions()] == [123]
    assert journal.query_one("SELECT status FROM trades WHERE ticket = 123")["status"] == "OPEN"


def test_live_close_commits_position_removal_and_trade_status(journal, executor):
    submit(executor)

    result = executor.close(123)

    assert result.ok
    assert journal.positions() == []
    assert journal.query_one("SELECT status FROM trades WHERE ticket = 123")["status"] == "CLOSED"


def test_live_close_broker_rejection_preserves_journal(journal, executor, gateway):
    submit(executor)
    gateway.close_position = lambda ticket: OrderResult(
        OrderOutcome.NOT_EXECUTED, Resolution.RETRY_SAFE, comment="rejected"
    )

    result = executor.close(123)

    assert not result.ok
    assert [row["ticket"] for row in journal.positions()] == [123]
    assert journal.query_one("SELECT status FROM trades WHERE ticket = 123")["status"] == "OPEN"
