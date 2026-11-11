import pandas as pd
import pytest

from engine.journal import Journal
from engine.scan_cycle import ScanCycle
from engine.signal_types import Signal
from engine.state import STATE_IDLE, StateMachine
from engine.worker.protocol_validation import decode_request


def _reply(data, direction="BUY"):
    request = decode_request(data)
    result = {key: request[key] for key in (
        "version", "request_id", "symbol", "bar_open_utc", "input_hash",
        "strategy_version", "config_hash")}
    result.update(direction=direction, confidence=0.8, reasons=[], agents=[])
    return result


@pytest.fixture
def setup_scan(tmp_path, monkeypatch):
    from engine.indicators.structure import Sweep
    import engine.indicators.structure as structure

    df = pd.DataFrame([
        {"time": 900 * (2000 + i), "open": 100.0, "high": 101.0,
         "low": 99.0, "close": 100.0, "tick_volume": 10}
        for i in range(210)
    ])
    monkeypatch.setattr(structure, "latest_sweep", lambda frame: Sweep(
        index=209, timestamp=None, direction="BUY", level=99.5, extreme=0.5,
        reclaimed=True))
    journal = Journal(tmp_path / "scan.db")
    state = StateMachine(journal)
    state.transition(STATE_IDLE, "ENABLE_AI")
    scanner = ScanCycle(["EURUSD"], interval_seconds=0, broker_offset_seconds=0)
    calls = {"baseline": 0, "risk": 0, "worker": 0}

    def baseline(symbol, frame):
        calls["baseline"] += 1
        return Signal(symbol, None, price=100)

    def risk(*args):
        calls["risk"] += 1
        return 0.1, "", []

    def run(mode, exchange=None, version="1.0.0", execution_mode="approve_first",
            writes_allowed=None):
        def client(data):
            calls["worker"] += 1
            return exchange(data) if exchange else _reply(data)

        return scanner.run(
            state=state, journal=journal, mode="PAPER",
            read_market=lambda symbols: {"symbols": {"EURUSD": {
                "market_open": True, "stale": False, "trade_mode": 4,
                "bid": 100.0, "ask": 100.0}}},
            read_history=lambda symbol: df, evaluate_strategy=baseline,
            build_order_intent=risk, brain_mode=mode,
            brain_settings={"weights": {}, "min_confidence": 0.55},
            strategy_version=version, execution_mode=execution_mode,
            worker_exchange=client, writes_allowed=writes_allowed,
        )

    return journal, scanner, calls, run


def test_none_never_calls_worker(setup_scan):
    journal, _, calls, run = setup_scan
    run("none")
    assert calls == {"baseline": 1, "risk": 0, "worker": 0}
    assert not journal.query("SELECT * FROM signals")


def test_shadow_preserves_baseline_and_journals_verdict(setup_scan):
    journal, _, calls, run = setup_scan
    run("shadow")
    assert calls == {"baseline": 1, "risk": 0, "worker": 1}
    assert journal.query("SELECT * FROM events WHERE category='brain_shadow'")
    assert not journal.query("SELECT * FROM signals")


def test_primary_constructs_local_signal_and_requires_risk(setup_scan):
    journal, _, calls, run = setup_scan
    run("primary")
    rows = journal.query("SELECT * FROM signals")
    assert len(rows) == 1 and rows[0]["status"] == "PENDING"
    assert rows[0]["direction"] == "BUY"
    assert rows[0]["stop_loss"] < rows[0]["entry_price"] < rows[0]["take_profit"]
    assert rows[0]["volume"] == 0.1
    assert calls == {"baseline": 0, "risk": 1, "worker": 1}
    run("primary")
    assert calls["worker"] == 1


@pytest.mark.parametrize("mode", ["primary", "shadow"])
def test_failure_never_changes_baseline_or_uses_stale_reply(setup_scan, mode):
    journal, _, calls, run = setup_scan

    def fail(data):
        raise TimeoutError("worker unavailable")

    run(mode, fail)
    assert calls["baseline"] == (mode == "shadow")
    assert calls["risk"] == 0
    assert not journal.query("SELECT * FROM signals")
    assert journal.query("SELECT * FROM events WHERE category='brain_worker'")


def test_primary_invalid_execution_mode_blocks_worker(setup_scan):
    journal, _, calls, run = setup_scan
    run("primary", execution_mode="auto")
    assert calls["worker"] == calls["baseline"] == calls["risk"] == 0
    assert not journal.query("SELECT * FROM signals")


@pytest.mark.parametrize("change", [
    {"symbol": "XAUUSD"}, {"bar_open_utc": 900}, {"request_id": "old"},
    {"approval": True}, {"risk": {}}, {"direction": "bad"},
])
def test_primary_refuses_invalid_worker_response(setup_scan, change):
    journal, _, calls, run = setup_scan

    def invalid(data):
        response = _reply(data)
        response.update(change)
        return response

    run("primary", invalid)
    assert calls["baseline"] == calls["risk"] == 0
    assert not journal.query("SELECT * FROM signals")
    assert journal.query("SELECT * FROM events WHERE category='brain_worker'")


def test_primary_requires_matching_local_sweep(setup_scan, monkeypatch):
    import engine.indicators.structure as structure

    journal, _, calls, run = setup_scan
    monkeypatch.setattr(structure, "latest_sweep", lambda frame: None)
    run("primary")
    rows = journal.query("SELECT * FROM signals")
    assert len(rows) == 1 and rows[0]["status"] == "REJECTED"
    assert rows[0]["reject_reason"] == "stop_quality"
    assert calls["risk"] == 0


def test_primary_version_changes_dedupe_key(setup_scan):
    journal, _, calls, run = setup_scan
    run("primary", version="1.0.0")
    run("primary", version="2.0.0")
    rows = journal.query("SELECT strategy, status FROM signals ORDER BY id")
    assert [(row["strategy"], row["status"]) for row in rows] == [
        ("brain.primary.1.0.0", "SUPERSEDED"),
        ("brain.primary.2.0.0", "PENDING"),
    ]
    assert calls["worker"] == calls["risk"] == 2


@pytest.mark.parametrize("mode", ["primary", "shadow"])
def test_preflight_change_during_worker_discards_result(setup_scan, mode):
    journal, _, calls, run = setup_scan
    gate = {"allowed": True}

    def disconnect(data):
        gate["allowed"] = False
        return _reply(data)

    run(mode, disconnect, writes_allowed=lambda: gate["allowed"])
    assert calls["worker"] == 1
    assert calls["baseline"] == calls["risk"] == 0
    assert not journal.query("SELECT * FROM signals")
