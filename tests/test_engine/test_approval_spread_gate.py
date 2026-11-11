import asyncio
from types import SimpleNamespace

import pytest

from engine.approval_flow import ApprovalFlow
from engine.config import RiskLimits as ConfigRiskLimits
from engine.notifications import telegram_service as telegram
from engine.risk import RiskEngine


class Gateway:
    def __init__(self, tick, point=0.00001):
        self.tick = tick
        self.point = point

    def symbol_info_tick(self, symbol):
        return self.tick

    def symbol_info(self, symbol):
        return SimpleNamespace(point=self.point)


class RecordingRisk(RiskEngine):
    def __init__(self):
        super().__init__()
        self.intents = []

    def evaluate(self, intent, account):
        self.intents.append(intent)
        return super().evaluate(intent, account)


@pytest.mark.parametrize("tick,point", [
    (None, 0.00001),
    (SimpleNamespace(bid=1.1, ask=1.1001), None),
    (SimpleNamespace(bid=1.1, ask=1.1001), 0.0),
    (SimpleNamespace(bid=1.1, ask=float("nan")), 0.00001),
])
def test_signal_missing_or_invalid_spread_blocks_before_risk(tick, point):
    risk = RecordingRisk()
    flow = ApprovalFlow(
        journal=None, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=risk, llm_client=None, executor=None,
        gateway=Gateway(tick, point),
        config=SimpleNamespace(risk=ConfigRiskLimits()),
    )
    flow._telegram_initialized = True
    result = asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1, stop_loss=1.09,
        take_profit=1.11, lot_size=0.01, rationale="test",
    ))
    assert result in ("blocked", "rejected")
    assert risk.intents == []


def test_signal_wide_spread_is_supplied_to_risk_and_blocks():
    risk = RecordingRisk()
    flow = ApprovalFlow(
        journal=None, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=risk, llm_client=None, executor=None,
        gateway=Gateway(SimpleNamespace(bid=1.1, ask=1.101)),
        config=SimpleNamespace(risk=ConfigRiskLimits(default_max_spread_points=10)),
    )
    flow._telegram_initialized = True
    result = asyncio.run(flow.process_signal(
        "EURUSD", confidence=80, entry=1.1, stop_loss=1.09,
        take_profit=1.11, lot_size=0.01, rationale="test",
    ))
    assert result == "rejected"
    assert risk.intents[0].spread_points == pytest.approx(100)


@pytest.mark.parametrize("tick,point", [
    (None, 0.00001),
    (SimpleNamespace(bid=1.1, ask=1.101), 0.00001),
    (SimpleNamespace(bid=1.1, ask=1.1001), None),
])
def test_yes_resamples_spread_and_blocks_missing_or_wide(monkeypatch, tick, point):
    monkeypatch.setattr(telegram, "_pending_trades", {})
    trade = telegram.PendingTrade(
        trade_id="spread-test", symbol="EURUSD", direction="BUY",
        entry=1.1, stop_loss=1.09, take_profit=1.11, lot_size=0.01,
        confidence=80, rationale="test",
    )
    telegram.store_pending_trade(trade)
    calls = []
    executor = SimpleNamespace(submit=lambda *args: calls.append(args))
    result = asyncio.run(telegram.process_yes_approval(
        trade.trade_id, executor, gateway=Gateway(tick, point),
        risk_engine=RiskEngine(),
    ))
    assert result != "executed"
    assert calls == []
