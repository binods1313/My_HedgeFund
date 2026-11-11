"""Journal-backed account inputs for explicitly configured offline PAPER."""

from __future__ import annotations

import math

from engine.equity import broker_today
from engine.risk import RiskConfigError


def _positive(value, label):
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise RiskConfigError(f"{label} unavailable") from exc
    if not math.isfinite(value) or value <= 0:
        raise RiskConfigError(f"{label} must be finite and positive")
    return value


class PaperAccount:
    def __init__(self, journal, specs, starting_balance):
        if journal is None or not specs:
            raise RiskConfigError("offline PAPER requires a journal and symbol specifications")
        self.journal = journal
        self.specs = {}
        for symbol, spec in specs.items():
            if not isinstance(symbol, str) or not symbol.strip() or not isinstance(spec, dict):
                raise RiskConfigError("invalid PAPER symbol specification")
            if symbol.upper() in self.specs:
                raise RiskConfigError(f"{symbol}: duplicate PAPER symbol specification")
            self.specs[symbol.upper()] = {
                "trade_tick_value": _positive(spec.get("trade_tick_value"), f"{symbol} tick value"),
                "trade_tick_size": _positive(spec.get("trade_tick_size"), f"{symbol} tick size"),
            }
        starting_balance = _positive(starting_balance, "PAPER starting balance")
        with journal.transaction():
            account = journal.query_one("SELECT starting_balance FROM paper_account WHERE id=1")
            if account is None:
                legacy = journal.query_one("SELECT COUNT(*) AS n FROM trades WHERE broker='PAPER'")
                if legacy["n"]:
                    raise RiskConfigError("legacy PAPER trades cannot seed offline accounting")
                journal.execute(
                    "INSERT INTO paper_account (id, starting_balance) VALUES (1, ?)",
                    (starting_balance,))
            elif float(account["starting_balance"]) != starting_balance:
                raise RiskConfigError("PAPER starting balance differs from persisted account")
            self._values()

    def _values(self):
        rows = self.journal.query(
            "SELECT p.*, t.broker, t.status AS trade_status, "
            "t.paper_tick_value, t.paper_tick_size FROM positions p "
            "LEFT JOIN trades t ON t.ticket=p.ticket")
        open_trades = self.journal.query_one(
            "SELECT COUNT(*) AS n FROM trades WHERE broker='PAPER' AND status='OPEN'")
        if len(rows) != open_trades["n"] or any(
                row["broker"] != "PAPER" or row["trade_status"] != "OPEN" for row in rows):
            raise RiskConfigError("PAPER positions and trades are inconsistent or mixed")
        for row in rows:
            spec = self.specs.get(str(row["symbol"]).upper())
            if (not spec or row["paper_tick_value"] != spec["trade_tick_value"]
                    or row["paper_tick_size"] != spec["trade_tick_size"]):
                raise RiskConfigError(
                    f'{row["symbol"]}: PAPER tick specification changed or unavailable')
        closed = self.journal.query_one(
            "SELECT COUNT(*) AS n, COUNT(paper_realized_pnl) AS known, "
            "COALESCE(SUM(paper_realized_pnl), 0) AS total FROM trades "
            "WHERE broker='PAPER' AND status='CLOSED'")
        if closed["n"] != closed["known"]:
            raise RiskConfigError("PAPER realized profit history is unavailable")
        start = self.journal.query_one(
            "SELECT starting_balance FROM paper_account WHERE id=1")["starting_balance"]
        balance = float(start) + float(closed["total"])
        unrealized = sum(self.profit(dict(row), row["price_current"]) for row in rows)
        equity = balance + unrealized
        if not math.isfinite(balance) or not math.isfinite(equity):
            raise RiskConfigError("PAPER account equity is invalid")
        return balance, equity, [dict(row) for row in rows]

    def profit(self, position, price):
        spec = self.specs.get(str(position["symbol"]).upper())
        if spec is None:
            raise RiskConfigError(f'{position["symbol"]}: PAPER tick specification unavailable')
        entry = _positive(position["price_open"], "PAPER entry")
        price = _positive(price, "PAPER mark")
        volume = _positive(position["volume"], "PAPER volume")
        side = position["side"]
        if side not in ("BUY", "SELL"):
            raise RiskConfigError("invalid PAPER position side")
        direction = 1 if side == "BUY" else -1
        return (price - entry) * direction * volume * (
            spec["trade_tick_value"] / spec["trade_tick_size"])

    def observe(self):
        balance, equity, positions = self._values()
        day = broker_today()
        self.journal.execute(
            "INSERT INTO paper_equity_baselines "
            "(trading_day, start_of_day_equity, peak_equity) VALUES (?, ?, ?) "
            "ON CONFLICT(trading_day) DO UPDATE SET "
            "peak_equity=MAX(peak_equity, excluded.peak_equity)",
            (day, equity, equity))
        self.journal.snapshot_equity(equity, balance=balance, paper_only=True)
        baseline = self.journal.query_one(
            "SELECT * FROM paper_equity_baselines WHERE trading_day=?", (day,))
        return balance, equity, positions, baseline

    def risk_state(self, risk):
        with self.journal.transaction():
            _, equity, positions, baseline = self.observe()
        risk.set_symbol_specs(self.specs)
        return risk.account_state_from_positions(
            equity=equity, start_of_day_equity=baseline["start_of_day_equity"],
            peak_equity=baseline["peak_equity"], open_positions=positions)
