import pytest

from engine.config import RiskLimits as ConfigRiskLimits
from engine.risk import AccountState, OrderIntent, RiskEngine, RiskLimits


def test_config_accepts_per_symbol_limit_with_default_two():
    assert ConfigRiskLimits().max_open_trades_per_symbol == 2
    assert ConfigRiskLimits(max_open_trades_per_symbol=1).max_open_trades_per_symbol == 1


def test_open_positions_count_all_magics_and_apply_per_symbol_cap():
    risk = RiskEngine(limits=RiskLimits(max_open_trades_per_symbol=2))
    risk.set_symbol_specs({
        "EURUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001},
        "GBPUSD": {"trade_tick_value": 1.0, "trade_tick_size": 0.00001},
    })
    positions = [
        {"symbol": "EURUSD", "volume": 0.1, "price_open": 1.1,
         "sl": 1.099, "magic": 100100},
        {"symbol": "eurusd", "volume": 0.1, "price_open": 1.1,
         "sl": 1.099, "magic": 999999},
    ]
    account = risk.account_state_from_positions(
        equity=100000, start_of_day_equity=100000, peak_equity=100000,
        open_positions=positions,
    )
    assert account.open_trades_per_symbol == {"EURUSD": 2}
    for symbol in ("EURUSD", "GBPUSD"):
        intent = OrderIntent(
            symbol=symbol, side="BUY", volume=0.1, entry_price=1.1,
            stop_loss=1.099, tick_value=1, tick_size=0.00001,
        )
        decision = risk.evaluate(intent, account)
        cap_violation = any("per-symbol" in reason for reason in decision.violations)
        assert cap_violation is (symbol == "EURUSD")


@pytest.mark.parametrize("value", [0, -1])
def test_invalid_per_symbol_cap_is_rejected(value):
    with pytest.raises(ValueError):
        RiskLimits(max_open_trades_per_symbol=value)


def test_missing_per_symbol_counts_for_open_positions_fails_closed():
    intent = OrderIntent(
        symbol="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
        stop_loss=1.099, tick_value=1, tick_size=0.00001,
    )
    account = AccountState(
        equity=100000, start_of_day_equity=100000, peak_equity=100000,
        open_trade_count=1, total_open_risk=10,
    )
    decision = RiskEngine().evaluate(intent, account)
    assert not decision.approved
    assert any("per-symbol" in reason for reason in decision.violations)


@pytest.mark.parametrize("counts", [{}, {"EURUSD": 0}, {"EURUSD": -1}])
def test_inconsistent_per_symbol_counts_fail_closed(counts):
    intent = OrderIntent(
        symbol="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
        stop_loss=1.099, tick_value=1, tick_size=0.00001,
    )
    account = AccountState(
        equity=100000, start_of_day_equity=100000, peak_equity=100000,
        open_trade_count=1, open_trades_per_symbol=counts, total_open_risk=10,
    )
    decision = RiskEngine().evaluate(intent, account)
    assert not decision.approved
    assert any("per-symbol" in reason for reason in decision.violations)
