import json
import sqlite3
from types import SimpleNamespace

import pytest

from engine.executor import PaperExecutor
from engine.journal import Journal
from test_engine.approval_support import bound_approval


@pytest.fixture
def journal(tmp_path):
    db = Journal(tmp_path / "engine.db")
    yield db
    db.close()


@pytest.fixture
def executor(journal):
    return PaperExecutor(
        journal=journal,
        tick_provider=lambda symbol: SimpleNamespace(bid=1.1, ask=1.1001),
    )


def submit(executor):
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09)
    return executor.submit(
        request, bound_approval(executor.journal, request, "risk-decision-123")
    )


def test_paper_submit_rolls_back_position_when_trade_insert_fails(journal, executor):
    journal.execute(
        "CREATE TRIGGER fail_trade BEFORE INSERT ON trades "
        "BEGIN SELECT RAISE(ABORT, 'trade insert failed'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="trade insert failed"):
        submit(executor)

    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT * FROM events") == []
    assert executor._positions == {}


def test_paper_submit_rolls_back_trade_and_position_when_decision_event_fails(
    journal, executor
):
    journal.execute(
        "CREATE TRIGGER fail_event BEFORE INSERT ON events "
        "BEGIN SELECT RAISE(ABORT, 'event insert failed'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="event insert failed"):
        submit(executor)

    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT * FROM events") == []
    assert executor._positions == {}


def test_paper_submit_rolls_back_when_linked_lifecycle_event_fails(journal, executor):
    journal.execute(
        "CREATE TRIGGER fail_lifecycle BEFORE INSERT ON events "
        "WHEN NEW.category = 'order_filled' "
        "BEGIN SELECT RAISE(ABORT, 'lifecycle insert failed'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="lifecycle insert failed"):
        submit(executor)

    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT * FROM events") == []
    assert executor._positions == {}


def test_paper_submit_commits_position_trade_and_decision_link(journal, executor):
    result = submit(executor)

    assert result.ok
    assert [row["ticket"] for row in journal.positions()] == [result.ticket]
    trades = journal.query("SELECT * FROM trades")
    assert len(trades) == 1
    assert trades[0]["ticket"] == result.ticket
    events = journal.query("SELECT * FROM events ORDER BY id")
    assert len(events) == 3
    assert all(
        json.loads(event["context_json"])["decision_id"] == "risk-decision-123"
        for event in events
    )
    assert result.ticket in executor._positions


def test_journal_transaction_rolls_back_and_preserves_autocommit(journal):
    journal.log_event("before", "outside transaction")
    with pytest.raises(RuntimeError, match="abort transaction"):
        with journal.transaction():
            journal.log_event("inside", "rolled back")
            raise RuntimeError("abort transaction")
    journal.log_event("after", "outside transaction")

    assert [row["category"] for row in journal.query("SELECT * FROM events")] == [
        "before",
        "after",
    ]
