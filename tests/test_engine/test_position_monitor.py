"""Position monitor: SL/TP every loop; both hit journals AMBIGUOUS_SL_TP."""
from __future__ import annotations

from types import SimpleNamespace

from engine.executor import PaperExecutor
from engine.journal import Journal
from test_engine.approval_support import bound_approval
import json


def _ticks(bid, ask):
    def provider(symbol):
        return SimpleNamespace(bid=bid, ask=ask)
    return provider


def test_ambiguous_sl_tp_closes_adverse_and_journals(tmp_path):
    journal = Journal(tmp_path / "mon.db")
    ex = PaperExecutor(journal=journal, tick_provider=_ticks(1.10000, 1.10002))
    request = ex.prepare_order("EURUSD", "BUY", 0.01, 1.09950, 1.10050)
    fill = ex.submit(request, bound_approval(journal, request, "mon-1"))
    assert fill.ok
    # A gap print that is both through SL and TP.
    ex.tick_provider = _ticks(1.09800, 1.10100)
    closed = ex.on_tick("EURUSD")
    assert len(closed) == 1
    assert closed[0]["reason"] == "AMBIGUOUS_SL_TP"
    event = journal.query_one(
        "SELECT context_json FROM events WHERE message = 'paper position closed'")
    ctx = json.loads(event["context_json"])
    assert ctx["reason"] == "AMBIGUOUS_SL_TP"
    assert journal.open_position_count() == 0
    journal.close()


def test_monitor_does_not_resurrect_a_closed_paper_trade(tmp_path):
    """UI close writes CLOSED; the engine process still holds the ticket."""
    journal = Journal(tmp_path / "ghost.db")
    engine_ex = PaperExecutor(journal=journal, tick_provider=_ticks(1.10000, 1.10002))
    request = engine_ex.prepare_order("EURUSD", "BUY", 0.01, 1.09500)
    fill = engine_ex.submit(request, bound_approval(journal, request, "ghost-1"))
    ui_ex = PaperExecutor(journal=journal, tick_provider=_ticks(1.10000, 1.10002))
    assert ui_ex.close(int(fill.ticket), reason="MANUAL").ok
    assert journal.open_position_count() == 0
    engine_ex.on_tick("EURUSD")
    assert journal.open_position_count() == 0
    assert journal.query_one(
        "SELECT status FROM trades WHERE ticket = ?",
        (int(fill.ticket),),
    )["status"] == "CLOSED"
    journal.close()


def test_monitor_runs_from_hydrated_journal(tmp_path):
    journal = Journal(tmp_path / "hyd.db")
    first = PaperExecutor(journal=journal, tick_provider=_ticks(1.10000, 1.10002))
    request = first.prepare_order("EURUSD", "BUY", 0.01, 1.09900)
    first.submit(request, bound_approval(journal, request, "hyd-1"))
    second = PaperExecutor(journal=journal, tick_provider=_ticks(1.09800, 1.09802))
    second.hydrate_from_journal()
    closed = second.on_tick("EURUSD")
    assert closed
    journal.close()
