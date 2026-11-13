"""Stage 7 — demo connector required tests (10/10)."""
import sqlite3
from types import SimpleNamespace

import pytest

from engine.account_guard import Fingerprint
from engine.demo_connector import DemoConnector, DemoConnectorError
from engine.equity import EquityTracker
from engine.executor import ExecutionRejected, LiveExecutor
from engine.gateway import OrderOutcome, OrderResult, Resolution
from engine.journal import Journal
from engine.risk import RiskConfigError, RiskEngine, RiskLimits


EXPECTED = Fingerprint(login=123, server="Demo", currency="USD")


class FakeGateway:
    def __init__(self, trade_mode=0, login=123, server="Demo", currency="USD",
                 positions=None, spread_points=10):
        self.trade_mode = trade_mode
        self.login = login
        self.server = server
        self.currency = currency
        self.positions = positions or []
        self.spread_points = spread_points
        self.sent = []
        self.closed = []

    def account_info(self):
        return SimpleNamespace(
            login=self.login, server=self.server, currency=self.currency,
            trade_mode=self.trade_mode, equity=9900.0)

    def symbol_info(self, symbol):
        return SimpleNamespace(
            point=0.00001, trade_tick_value=1.0, trade_tick_size=0.00001)

    def symbol_info_tick(self, symbol):
        # bid is fixed; ask = bid + spread_points * point. With the default
        # spread (10 points) ask == 1.10, which matches the candidate entry.
        bid = 1.0999
        ask = bid + self.spread_points * 0.00001
        return SimpleNamespace(bid=bid, ask=ask)

    def positions_get_for_risk(self):
        return self.positions

    def send_order(self, payload):
        self.sent.append(payload)
        return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=9001)

    def close_position(self, ticket):
        self.closed.append(ticket)
        return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=ticket)


@pytest.fixture
def journal(tmp_path):
    db = Journal(tmp_path / "connector.db")
    EquityTracker(db).observe(10000.0)
    yield db
    db.close()


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def connector(journal, gateway):
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gateway, live_confirmed=True,
                            demo_boundary=_boundary(gateway))
    return DemoConnector(
        gateway=gateway, journal=journal, risk_engine=risk, executor=executor,
        state_machine=SimpleNamespace(state="IDLE"),
        expected_fingerprint=EXPECTED)


def _boundary(gateway):
    from engine.executor import DemoExecutionBoundary
    return DemoExecutionBoundary(EXPECTED, gateway)


def candidate(connector, **kw):
    args = dict(symbol="EURUSD", side="BUY", entry=1.10, stop_loss=1.09,
                take_profit=1.11, lot_size=0.01)
    args.update(kw)
    return connector.stage5_candidate_to_pending(**args)


# 1. Demo account accepted -------------------------------------------------
def test_demo_account_accepted(connector, journal, gateway):
    trade_id, _, _, _ = candidate(connector)
    out = connector.approve_and_submit(trade_id)
    assert out["status"] == "executed"
    assert gateway.sent, "a demo broker request must be issued"
    assert gateway.sent[0]["symbol"] == "EURUSD"
    assert [row["ticket"] for row in journal.positions()] == [9001]
    assert journal.query_one("SELECT status FROM trades WHERE ticket=9001")["status"] == "OPEN"


# 2. Real account rejected --------------------------------------------------
def test_real_account_rejected(journal):
    gw = FakeGateway(trade_mode=2)  # REAL
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    trade_id, _, _, _ = candidate(connector)
    with pytest.raises((DemoConnectorError, ExecutionRejected)):
        connector.approve_and_submit(trade_id)
    assert gw.sent == []


# 3. Contest account rejected -----------------------------------------------
def test_contest_account_rejected(journal):
    gw = FakeGateway(trade_mode=1)  # CONTEST
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    trade_id, _, _, _ = candidate(connector)
    with pytest.raises((DemoConnectorError, ExecutionRejected)):
        connector.approve_and_submit(trade_id)
    assert gw.sent == []


# 4. Fingerprint mismatch rejected -------------------------------------------
def test_fingerprint_mismatch_rejected(journal):
    gw = FakeGateway(login=999)  # differs from EXPECTED
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    trade_id, _, _, _ = candidate(connector)
    with pytest.raises((DemoConnectorError, ExecutionRejected)):
        connector.approve_and_submit(trade_id)
    assert gw.sent == []


# 5. Wrong-side stop rejected -------------------------------------------------
def test_wrong_side_stop_rejected(connector):
    with pytest.raises(ExecutionRejected, match="stop geometry"):
        candidate(connector, side="BUY", entry=1.10, stop_loss=1.15)


# 6. Spread violation rejected -------------------------------------------------
def test_spread_violation_rejected(journal):
    gw = FakeGateway(spread_points=500)  # far above 30-point limit
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    # Align the planned entry with the wide-spread quote so the spread gate
    # itself is the rejecting check (not the entry-changed check).
    ask = gw.symbol_info_tick("EURUSD").ask
    with pytest.raises(DemoConnectorError, match="risk gate rejected"):
        candidate(connector, entry=ask)
    assert gw.sent == []


# 7. Per-symbol cap rejected ----------------------------------------------------
def test_per_symbol_cap_rejected(journal):
    # Two open EURUSD positions (our magic, with spec) => 3rd must be blocked.
    pos = {"symbol": "EURUSD", "volume": 0.1, "price_open": 1.1,
           "sl": 1.09, "magic": 100100}
    gw = FakeGateway(positions=[pos, dict(pos)])
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    with pytest.raises(DemoConnectorError, match="risk gate rejected"):
        candidate(connector)
    assert gw.sent == []


# 8. Emergency stop blocks -------------------------------------------------------
def test_emergency_stop_blocks(connector):
    connector.state_machine.state = "EMERGENCY_STOP"
    with pytest.raises(DemoConnectorError, match="EMERGENCY_STOP"):
        candidate(connector)
    assert connector.gateway.sent == []


# 9. Journal rollback ------------------------------------------------------------
def test_journal_rollback(journal, connector, gateway):
    journal.execute(
        "CREATE TRIGGER fail_trade BEFORE INSERT ON trades "
        "BEGIN SELECT RAISE(ABORT, 'trade insert failed'); END")
    trade_id, _, _, _ = candidate(connector)
    with pytest.raises(DemoConnectorError, match="execution did not proceed"):
        connector.approve_and_submit(trade_id)
    assert gateway.sent, "broker request was attempted before journal write"
    # The submit transaction rolled back: no position, no trade row, and no
    # fill event referencing the would-be ticket (9001).
    assert journal.positions() == []
    assert journal.query("SELECT * FROM trades") == []
    assert journal.query("SELECT COUNT(*) AS n FROM events WHERE json_extract(context_json, '$.ticket') = 9001")[0]["n"] == 0


# 10. Duplicate approval blocked ---------------------------------------------------
def test_duplicate_approval_blocked(connector):
    trade_id, _, _, _ = candidate(connector)
    assert connector.approve_and_submit(trade_id)["status"] == "executed"
    with pytest.raises(DemoConnectorError, match="duplicate approval blocked"):
        connector.approve_and_submit(trade_id)


# 11. A caller-supplied trade_id (decision_id) round-trips to execution ----
def test_fixed_trade_id_roundtrip(connector, journal, gateway):
    trade_id, _, _, _ = candidate(connector, trade_id="dec-abc-123")
    assert trade_id == "dec-abc-123"
    out = connector.approve_and_submit(trade_id)
    assert out["status"] == "executed"
    assert gateway.sent and gateway.sent[0]["symbol"] == "EURUSD"
    assert [row["ticket"] for row in journal.positions()] == [9001]


# 12. Live quote drift within tolerance executes at the live price ----------
def test_live_drift_within_tolerance_executes(journal):
    # Signal entry 1.10; live ask 1.1015 = 150 points away (point 1e-5),
    # within the default 30-point... no — use a gateway that reports a small
    # controlled drift. point=1e-5, so 10 points = 0.0001.
    gw = FakeGateway(spread_points=10)  # ask = 1.0999 + 10*1e-5
    gw.symbol_info_tick = lambda symbol: SimpleNamespace(bid=1.1000, ask=1.1001)
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    # entry 1.10, ask 1.1001 -> drift 10 points <= 30 tolerance
    trade_id, _, _, _ = candidate(connector, entry=1.10,
                                   stop_loss=1.09, take_profit=1.11)
    out = connector.approve_and_submit(trade_id)
    assert out["status"] == "executed"
    assert gw.sent and gw.sent[0]["price"] == 1.1001
    assert [row["ticket"] for row in journal.positions()] == [9001]


# 13. Live quote drift beyond tolerance is refused --------------------------
def test_live_drift_beyond_tolerance_refused(journal):
    gw = FakeGateway(spread_points=10)
    gw.symbol_info_tick = lambda symbol: SimpleNamespace(bid=1.1000, ask=1.1050)
    risk = RiskEngine(journal=journal, limits=RiskLimits())  # 30-point tolerance
    executor = LiveExecutor(journal=journal, gateway=gw, live_confirmed=True,
                            demo_boundary=_boundary(gw))
    connector = DemoConnector(gateway=gw, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    # entry 1.10 vs ask 1.1050 -> 500 points, far beyond 30
    with pytest.raises((DemoConnectorError, ExecutionRejected, RiskConfigError)):
        candidate(connector, entry=1.10, stop_loss=1.09, take_profit=1.11)
    assert gw.sent == []


# 14. Restart recovery: pending trade is rehydrated from the journal -------
def test_approve_restores_pending_trade_after_restart(journal, gateway):
    # First "process" registers the pending trade (populates the cache).
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gateway, live_confirmed=True,
                            demo_boundary=_boundary(gateway))
    connector = DemoConnector(gateway=gateway, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)
    trade_id, _, _, _ = candidate(connector, trade_id="dec-restore-1")
    # In production the scan also writes the signals row with the same
    # decision_id, the journal source for restart recovery. Mirror that:
    journal.execute(
        "INSERT INTO signals (symbol, direction, score, bar_ts, ts, "
        "decision_id, status, strategy, timeframe, entry_price, stop_loss, "
        "take_profit, volume, expires_at, blocks_json, is_test, strategy_version) "
        "VALUES ('EURUSD', 'BUY', 1.0, 1_750_000_000, "
        "'2026-11-04T10:00:00+00:00', ?, 'PENDING', 'confluence', 'M15', "
        "1.10, 1.09, 1.11, 0.01, "
        "'2026-11-04T10:15:00+00:00', '{}', 0, '1.0.0')",
        (trade_id,))
    # Simulate a process restart: clear the in-memory pending cache.
    from engine.notifications import telegram_service as svc
    # A fresh connector object models the new process; the journal (and the
    # signal row) still holds the candidate. We call approve_and_submit
    # directly on a NEW connector whose cache is empty.
    connector2 = DemoConnector(gateway=gateway, journal=journal, risk_engine=risk,
                               executor=executor,
                               state_machine=SimpleNamespace(state="IDLE"),
                               expected_fingerprint=EXPECTED)
    from engine.notifications.telegram_service import cleanup_pending_trades
    cleanup_pending_trades()
    assert svc.pending_trade_count() == 0
    out = connector2.approve_and_submit(trade_id)
    assert out["status"] == "executed"
    assert gateway.sent and gateway.sent[0]["symbol"] == "EURUSD"
    assert [row["ticket"] for row in journal.positions()] == [9001]
