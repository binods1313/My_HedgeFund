from types import SimpleNamespace

import pytest

from engine.executor import ExecutionRejected, OrderRequest, PaperExecutor, order_fingerprint
from engine.risk import RiskEngine
from scripts.stage5_strategy_shadow import blend


def verdict():
    return SimpleNamespace(
        symbol="EURUSD",
        agents=[{"agent": "02", "ok": True, "label": "BULLISH", "confidence": 0.8}])


def test_missing_broker_spec_is_marked_shadow_only():
    candidate = blend(verdict(), 1.1, 0.001)
    assert candidate.sizing == "shadow_non_broker"
    assert candidate.lots is None


def test_broker_spec_uses_lots_and_live_equity():
    risk = RiskEngine()
    risk.set_symbol_specs({"EURUSD": {
        "trade_tick_value": 1.0, "trade_tick_size": 0.00001,
        "trade_contract_size": 100000, "volume_min": 0.01,
        "volume_max": 100, "volume_step": 0.01}})
    candidate = blend(verdict(), 1.1, 0.001, risk_engine=risk, equity=10000)
    assert candidate.sizing == "broker"
    assert candidate.lots == pytest.approx(0.02)
    assert candidate.units == 2000


def test_tagged_shadow_request_cannot_be_submitted(tmp_path):
    from engine.journal import Journal
    from test_engine.approval_support import bound_approval

    journal = Journal(tmp_path / "test.db")
    request = OrderRequest("EURUSD", "BUY", 0.1, 1.09, entry=1.1,
                           sizing="shadow_non_broker")
    with pytest.raises(ExecutionRejected, match="shadow_non_broker"):
        PaperExecutor(journal=journal).submit(request, bound_approval(journal, request))
    journal.close()


def test_sizing_tag_is_carried_and_bound_to_approval():
    executor = PaperExecutor()
    request = executor.prepare_order("EURUSD", "BUY", 0.1, 1.09,
                                     entry=1.1, sizing="shadow_non_broker")
    assert request.sizing == "shadow_non_broker"
    untagged = OrderRequest("EURUSD", "BUY", 0.1, 1.09, entry=1.1)
    assert order_fingerprint(request) != order_fingerprint(untagged)
