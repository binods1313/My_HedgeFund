import pytest
from types import SimpleNamespace

from engine.executor import ExecutionRejected, LiveExecutor, PaperExecutor
from engine.risk import AccountState, OrderIntent, RiskEngine


@pytest.mark.parametrize("side,stop", [
    ("BUY", 1.11), ("BUY", 1.10),
    ("SELL", 1.09), ("SELL", 1.10),
])
def test_evaluate_rejects_wrong_side_or_equal_stop(side, stop):
    intent = OrderIntent(
        symbol="EURUSD", side=side, volume=0.01,
        entry_price=1.10, stop_loss=stop, tick_value=1, tick_size=0.00001,
    )
    account = AccountState(
        equity=100000, start_of_day_equity=100000, peak_equity=100000,
        total_open_risk=0,
    )
    assert not RiskEngine().evaluate(intent, account).approved


@pytest.mark.parametrize("executor", [
    PaperExecutor(), LiveExecutor(live_confirmed=True),
])
@pytest.mark.parametrize("side,stop", [
    ("BUY", 1.11), ("BUY", 1.10),
    ("SELL", 1.09), ("SELL", 1.10),
])
def test_prepare_rejects_wrong_side_or_equal_stop(executor, side, stop):
    with pytest.raises(ExecutionRejected):
        executor.prepare_order("EURUSD", side, 0.01, stop, entry=1.10)


@pytest.mark.parametrize("executor", [
    PaperExecutor(), LiveExecutor(live_confirmed=True),
])
def test_prepare_rejects_missing_entry(executor):
    with pytest.raises(ExecutionRejected):
        executor.prepare_order("EURUSD", "BUY", 0.01, 1.09)


@pytest.mark.parametrize("side,stop,expected", [
    ("BUY", 1.09, 1.1001), ("SELL", 1.11, 1.10),
])
def test_paper_prepare_uses_planned_quote(side, stop, expected):
    tick = SimpleNamespace(bid=1.10, ask=1.1001)
    executor = PaperExecutor(tick_provider=lambda symbol: tick)
    request = executor.prepare_order("EURUSD", side, 0.01, stop)
    assert request.entry == expected


@pytest.mark.parametrize("side,stop", [
    ("BUY", 1.09), ("SELL", 1.11),
])
def test_evaluate_accepts_valid_geometry(side, stop):
    intent = OrderIntent(
        symbol="EURUSD", side=side, volume=0.01,
        entry_price=1.10, stop_loss=stop, tick_value=1, tick_size=0.00001,
    )
    account = AccountState(
        equity=100000, start_of_day_equity=100000, peak_equity=100000,
        total_open_risk=0,
    )
    assert RiskEngine().evaluate(intent, account).approved
