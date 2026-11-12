"""Stage 7 dry-run — prove a demo trade COULD be sent, without sending one.

Runs the full controlled demo path against FAKES only:
  - FakeGateway (demo account, records every broker request; never touches MT5)
  - real Journal (sqlite temp file)
  - real RiskEngine + DemoExecutionBoundary + LiveExecutor (the actual engine code)

Prints: payload mapping, approval object, journal rows, broker request, and the
final proof. Exit 0 only if every gate passed and the broker request was
captured (never actually sent anywhere).
"""
from __future__ import annotations

import os
import sys
import tempfile
from types import SimpleNamespace

# Ensure the repo root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from engine.account_guard import Fingerprint  # noqa: E402
from engine.demo_connector import DemoConnector  # noqa: E402
from engine.equity import EquityTracker  # noqa: E402
from engine.executor import DemoExecutionBoundary, LiveExecutor  # noqa: E402
from engine.gateway import OrderOutcome, OrderResult, Resolution  # noqa: E402
from engine.journal import Journal  # noqa: E402
from engine.risk import RiskEngine, RiskLimits  # noqa: E402


EXPECTED = Fingerprint(login=123, server="Demo", currency="USD")


class FakeGateway:
    """A demo broker that records requests instead of sending them."""

    def __init__(self):
        self.sent = []
        self.closed = []

    def account_info(self):
        return SimpleNamespace(login=123, server="Demo", currency="USD",
                               trade_mode=0, equity=9900.0)

    def symbol_info(self, symbol):
        return SimpleNamespace(point=0.00001, trade_tick_value=1.0,
                               trade_tick_size=0.00001)

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1.0999, ask=1.10)

    def positions_get_for_risk(self):
        return []

    def send_order(self, payload):
        self.sent.append(payload)
        return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=9001)

    def close_position(self, ticket):
        self.closed.append(ticket)
        return OrderResult(OrderOutcome.EXECUTED, Resolution.PROCEED, ticket=ticket)


def main() -> int:
    tmpdir = tempfile.mkdtemp(prefix="stage7_dryrun_")
    journal = Journal(os.path.join(tmpdir, "demo.db"))
    EquityTracker(journal).observe(10000.0)

    gateway = FakeGateway()
    risk = RiskEngine(journal=journal, limits=RiskLimits())
    executor = LiveExecutor(journal=journal, gateway=gateway, live_confirmed=True,
                            demo_boundary=DemoExecutionBoundary(EXPECTED, gateway))
    connector = DemoConnector(gateway=gateway, journal=journal, risk_engine=risk,
                              executor=executor,
                              state_machine=SimpleNamespace(state="IDLE"),
                              expected_fingerprint=EXPECTED)

    print("== Stage 7 dry-run (fakes only; no MT5) ==")
    print(f"journal: {journal.path}")
    print(f"expected fingerprint: {EXPECTED}\n")

    trade_id, request, decision_id, fingerprint = (
        connector.stage5_candidate_to_pending(
            symbol="EURUSD", side="BUY", entry=1.10, stop_loss=1.09,
            take_profit=1.11, lot_size=0.01, comment="dryrun-stage5"))

    print("1) Stage5 candidate -> OrderRequest (payload mapping)")
    print(f"   symbol={request.symbol} side={request.side} volume={request.volume}")
    print(f"   entry={request.entry} sl={request.sl} tp={request.tp}")
    print(f"   strategy_version={request.strategy_version}")
    print(f"   fingerprint={fingerprint[:16]}...")
    print(f"   risk_decision_id={decision_id}\n")

    out = connector.approve_and_submit(trade_id)
    print("2) Human approval (approve_first) -> demo submit")
    print(f"   outcome={out['status']}\n")

    print("3) Broker request captured by FAKE gateway (never sent)")
    for payload in gateway.sent:
        print(f"   {payload}")
    print()

    print("4) Journal rows written")
    print("   positions:", journal.positions())
    trades = journal.query("SELECT ticket, symbol, side, volume, status, broker FROM trades")
    print("   trades:  ", trades)
    events = journal.query(
        "SELECT category, message FROM events "
        "WHERE category IN ('trade','telegram','connector') ORDER BY id")
    print("   events:  ", [e["category"] for e in events[:8]])
    print()

    # Proof
    sent = gateway.sent
    ok = (out["status"] == "executed" and len(sent) == 1
          and sent[0]["symbol"] == "EURUSD"
          and [r["ticket"] for r in journal.positions()] == [9001]
          and any(r["status"] == "OPEN" for r in trades))
    print("PROOF: a demo trade could be safely sent (all gates passed, "
          f"payload mapped, journal rows written) -> {ok}")
    print("No MT5 order was sent: the broker request was captured by a fake "
          "gateway and never reached any terminal.")
    journal.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
