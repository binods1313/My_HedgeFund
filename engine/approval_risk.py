"""Broker-sourced inputs for approval-time risk checks."""

from __future__ import annotations

import math
from collections.abc import Mapping

from engine.equity import EquityTracker
from engine.risk import RiskConfigError, RiskEngine


def _positive_number(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise RiskConfigError(f"{name} unavailable") from exc
    if not math.isfinite(number) or number <= 0:
        raise RiskConfigError(f"{name} invalid")
    return number


def broker_account_state(gateway, journal, risk: RiskEngine, symbol: str,
                         equity_tracker=None):
    """Fetch current broker inputs and today's persisted equity baselines."""
    if gateway is None or journal is None:
        raise RiskConfigError("broker gateway and journal are required")
    account = gateway.account_info()
    if account is None:
        raise RiskConfigError("broker account unavailable")
    equity = _positive_number(getattr(account, "equity", None), "equity")
    if equity_tracker is not None and equity_tracker.journal is not journal:
        raise RiskConfigError("equity tracker uses a different journal")
    baselines = (equity_tracker or EquityTracker(journal)).current()
    if baselines is None or baselines.peak_is_stale:
        raise RiskConfigError("current equity baselines unavailable")
    start = _positive_number(baselines.start_of_day_equity, "start-of-day equity")
    peak = _positive_number(baselines.peak_equity, "peak equity")

    broker_positions = gateway.positions_get_for_risk()
    if broker_positions is None:
        raise RiskConfigError("broker positions unavailable")
    positions = []
    for position in broker_positions:
        if isinstance(position, Mapping):
            position = dict(position)
        elif hasattr(position, "_asdict"):
            position = position._asdict()
        else:
            raise RiskConfigError("broker position has no structured fields")
        if not position.get("symbol"):
            raise RiskConfigError("broker position has no symbol")
        positions.append(position)

    specs = {}
    for name in {symbol.upper(), *(str(p["symbol"]).upper() for p in positions)}:
        info = gateway.symbol_info(name)
        if info is None:
            if name == symbol.upper():
                raise RiskConfigError(f"{name}: broker specification unavailable")
            continue
        try:
            specs[name] = {
                "trade_tick_value": _positive_number(
                    getattr(info, "trade_tick_value", None), f"{name} tick value"),
                "trade_tick_size": _positive_number(
                    getattr(info, "trade_tick_size", None), f"{name} tick size"),
                "trade_contract_size": getattr(info, "trade_contract_size", None),
                "volume_min": getattr(info, "volume_min", None),
                "volume_max": getattr(info, "volume_max", None),
                "volume_step": getattr(info, "volume_step", None),
            }
        except RiskConfigError:
            if name == symbol.upper():
                raise
    risk.set_symbol_specs(specs)
    return risk.account_state_from_positions(
        equity=equity, start_of_day_equity=start, peak_equity=peak,
        open_positions=positions,
    )
