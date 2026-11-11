from types import SimpleNamespace

import pytest

from engine.approval_flow import ApprovalError, ApprovalFlow
from engine.config import RiskLimits as ConfigRiskLimits
from engine.risk import RiskEngine


def build_flow(config):
    return ApprovalFlow(
        journal=None, state_machine=SimpleNamespace(state="IDLE"),
        risk_engine=RiskEngine(), llm_client=None, executor=None,
        gateway=None, config=config,
    )


def test_approval_flow_applies_all_configured_risk_limits():
    limits = ConfigRiskLimits(
        risk_per_trade_pct=0.5, max_open_trades_per_symbol=1,
        daily_loss_limit_pct=2, max_drawdown_pct=8, max_open_trades=3,
        max_total_exposure_pct=4, default_max_spread_points=7,
    )
    flow = build_flow(SimpleNamespace(risk=limits))
    for field, value in limits.model_dump().items():
        assert getattr(flow.risk_engine.limits, field) == value


def test_approval_flow_refuses_missing_risk_config():
    with pytest.raises((ApprovalError, ValueError, AttributeError), match="risk"):
        build_flow(SimpleNamespace())


def test_engine_signal_approval_applies_configured_limits():
    from engine.signal_approval import ApprovalContext

    limits = ConfigRiskLimits(max_open_trades_per_symbol=1,
                              default_max_spread_points=7)
    risk = RiskEngine()
    engine = SimpleNamespace(
        config=SimpleNamespace(mode="PAPER", risk=limits),
        journal=None, state=SimpleNamespace(state="IDLE"),
        gateway=None, guard=None, risk=risk, executor=None,
    )
    ApprovalContext.from_engine(engine)
    assert risk.limits.max_open_trades_per_symbol == 1
    assert risk.limits.default_max_spread_points == 7
