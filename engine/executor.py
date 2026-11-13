"""Order execution.

PaperExecutor and LiveExecutor share one interface so that testing PAPER proves
something about the surrounding machinery. If they diverged, a passing PAPER run
would say nothing about the live path.

Invariants enforced here rather than at call sites:

  - Every order carries a broker-side stop loss. An order without one is never
    submitted.
  - An order cannot be submitted unless the risk gate approved it.
  - EMERGENCY_STOP and PAUSED block submission.
  - LIVE mode requires an explicit confirmation in addition to the config flag.

The Phase 1 risk stub rejects everything, so no trade can reach the broker before
Phase 3 ships a real gate. That is deliberate: a stub that approved would be
dangerous.
"""

from __future__ import annotations

import json
import hashlib
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from engine.gateway import Gateway, OrderOutcome, OrderResult
from engine.config import STRATEGY_VERSION
from engine.account_guard import Fingerprint, fingerprint_from_account
from engine.journal import (
    ApprovalTokenError,
    HumanApprovalToken,
    STATE_EMERGENCY_STOP,
    STATE_PAUSED,
    TRADE_CLOSED,
    TRADE_FAILED,
    TRADE_OPEN,
    Journal,
    utc_now_iso,
)
from engine.risk import stop_geometry_ok


def _highest_journal_ticket(journal: Journal | None) -> int:
    """Largest ticket already stored, or 0 when the journal is empty."""
    if journal is None:
        return 0
    highs: list[int] = []
    for table in ("trades", "positions"):
        try:
            row = journal.query_one(f"SELECT MAX(ticket) AS n FROM {table}")
        except Exception:  # noqa: BLE001
            continue
        if row is not None and row["n"] is not None:
            highs.append(int(row["n"]))
    return max(highs) if highs else 0


def _decision_id_for_ticket(journal: Journal, ticket: int) -> str:
    """The decision id last journaled for this ticket, or empty."""
    try:
        rows = journal.query(
            "SELECT context_json FROM events "
            "WHERE json_extract(context_json, '$.ticket') = ? "
            "ORDER BY id DESC LIMIT 8",
            (int(ticket),),
        )
    except Exception:  # noqa: BLE001
        return ""
    for row in rows:
        try:
            ctx = json.loads(row["context_json"] or "{}")
        except (TypeError, ValueError):
            continue
        did = ctx.get("decision_id")
        if did:
            return str(did)
    return ""

MODE_PAPER = "PAPER"
MODE_LIVE = "LIVE"

# Confirmation phrase required before LIVE may be used.
LIVE_CONFIRMATION_PHRASE = "ENABLE LIVE TRADING"


class ExecutionRejected(RuntimeError):
    """An order was refused before submission."""


@dataclass(frozen=True)
class DemoExecutionBoundary:
    expected_fingerprint: Fingerprint
    gateway: Gateway

    def verify(self) -> None:
        expected = self.expected_fingerprint
        if (expected is None or type(expected.login) is not int or expected.login <= 0
                or not isinstance(expected.server, str) or not expected.server.strip()
                or not isinstance(expected.currency, str) or not expected.currency.strip()):
            raise ExecutionRejected("DEMO boundary: incomplete expected fingerprint")
        if self.gateway is None:
            raise ExecutionRejected("DEMO boundary: account gateway unavailable")
        try:
            account = self.gateway.account_info()
        except (RuntimeError, OSError, TimeoutError) as exc:
            raise ExecutionRejected("DEMO boundary: account unavailable") from exc
        if account is None:
            raise ExecutionRejected("DEMO boundary: account unavailable")
        mode = getattr(account, "trade_mode", None)
        if type(mode) is not int or mode != 0:
            raise ExecutionRejected("DEMO boundary: non-demo or unknown trade mode")
        actual = fingerprint_from_account(account)
        if (type(actual.login) is not int or actual.login <= 0
                or not isinstance(actual.server, str) or not actual.server.strip()
                or not isinstance(actual.currency, str) or not actual.currency.strip()):
            raise ExecutionRejected("DEMO boundary: incomplete account fingerprint")
        try:
            matches = expected.matches(actual)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ExecutionRejected("DEMO boundary: invalid account fingerprint") from exc
        if not matches:
            raise ExecutionRejected("DEMO boundary: account fingerprint mismatch")


# Tolerance (points) for live execution when the market has moved from the
# signal's reference entry. Matches RiskLimits.max_entry_drift_points default.
_ENTRY_DRIFT_POINTS = 30.0


@dataclass(frozen=True)
class OrderRequest:
    """A validated intent to trade. Constructed by prepare_order()."""

    symbol: str
    side: str                 # BUY | SELL
    volume: float
    sl: float
    tp: float | None = None
    comment: str = ""
    magic: int = 100100
    entry: float | None = None
    strategy_version: str = STRATEGY_VERSION
    sizing: str | None = None

    def __post_init__(self):
        if self.side not in ("BUY", "SELL"):
            raise ValueError(f"side must be BUY or SELL, got {self.side!r}")
        if self.volume <= 0:
            raise ValueError(f"volume must be > 0, got {self.volume}")


def order_fingerprint(request: OrderRequest) -> str:
    for name in ("volume", "entry", "sl"):
        value = getattr(request, name)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ExecutionRejected(f"invalid order {name}")
    if request.tp is not None and (
        not isinstance(request.tp, (int, float)) or
        not math.isfinite(request.tp) or request.tp < 0
    ):
        raise ExecutionRejected("invalid order target")
    if not request.symbol or not request.strategy_version:
        raise ExecutionRejected("missing symbol or strategy version")
    values = (request.symbol.upper(), request.side.upper(), repr(request.volume),
              repr(request.entry), repr(request.sl), repr(request.tp or 0.0),
              request.strategy_version)
    if request.sizing is not None:
        values += (request.sizing,)
    return hashlib.sha256("|".join(values).encode("utf-8")).hexdigest()


def entry_drift_points(entry: float, price: float, point: float | None) -> float:
    """Distance, in price points, between the reference entry and a live price."""
    if not point:
        return 0.0 if entry == price else float("inf")
    return abs(float(price) - float(entry)) / float(point)


@dataclass
class ExecutionResult:
    ok: bool
    status: str
    ticket: int | None = None
    price: float | None = None
    message: str = ""
    resolution: str | None = None
    mode: str = MODE_PAPER


@dataclass(frozen=True)
class RiskApproval:
    """Order-bound, journal-verified risk and one-use human approval."""

    approved: bool
    decision_id: str = ""
    symbol: str = ""
    risk_amount: float | None = None
    risk_pct: float | None = None
    reasons: tuple[str, ...] = ()
    fingerprint: str = ""
    approval_ref: HumanApprovalToken | None = None
    correlation_id: str = ""

    def __bool__(self) -> bool:
        return self.approved

    @classmethod
    def from_decision(cls, decision, symbol: str = "") -> "RiskApproval":
        """Represent a risk verdict; this alone does not authorize submission."""
        return cls(
            approved=bool(decision.approved),
            decision_id=f"{decision.approved}:{symbol}",
            symbol=symbol,
            risk_amount=getattr(decision, "risk_amount", None),
            risk_pct=getattr(decision, "risk_pct", None),
            # RiskDecision keeps violations (what failed) and reasons (what
            # passed). Only violations belong in a refusal: an approval's
            # "reasons" are confirmations, and surfacing them as justification
            # for a rejection would read as a contradiction.
            reasons=tuple(getattr(decision, "violations", ()) or ()),
        )


@dataclass
class LiveGuard:
    """Re-checks structure immediately before dispatch.

    An intent approved 45 seconds ago may no longer describe the market. The
    expensive checks (spread, gate) are not repeated here, but invalidation is,
    because a setup whose 100% swing anchor has been breached is dead however
    recent the approval.

    Deliberately cheap: one quote read and one comparison. Anything it cannot
    evaluate blocks, since a guard that cannot see the price must not assume the
    structure held.
    """

    #: Called with the symbol and returning a current price, or None.
    price_provider: Any = None
    #: Called with (symbol) and returning True when the swing anchor is breached.
    invalidation_check: Any = None

    def verify(self, symbol: str) -> tuple[bool, str]:
        """Returns (ok, reason). ok=False blocks dispatch."""
        if self.invalidation_check is None:
            return True, "no invalidation check configured"

        try:
            breached = self.invalidation_check(symbol)
        except Exception as exc:   # noqa: BLE001
            return False, (
                f"invalidation check raised {type(exc).__name__}; treating the "
                f"setup as invalidated rather than assuming it held"
            )

        if breached:
            return False, (
                "price crossed the 100% swing anchor; the structure this "
                "intent was built on no longer exists"
            )
        return True, "invalidation clear"


@dataclass
class Executor(ABC):
    """Base for both execution modes."""

    mode: str = MODE_PAPER
    journal: Journal | None = None
    gateway: Gateway | None = None
    live_guard: "LiveGuard | None" = None

    @abstractmethod
    def prepare_order(self, symbol: str, side: str, volume: float, sl: float,
                      tp: float | None = None, comment: str = "",
                      entry: float | None = None,
                      sizing: str | None = None) -> OrderRequest:
        """Build and validate an OrderRequest."""

    @abstractmethod
    def submit(self, request: OrderRequest,
               risk_approved: RiskApproval) -> ExecutionResult:
        """Send a prepared order, subject to every gate."""

    @abstractmethod
    def close(self, ticket: int) -> ExecutionResult:
        """Close an open position."""

    # -- shared gates ----------------------------------------------------

    @staticmethod
    def _check_sl(request: OrderRequest) -> None:
        """Refuse an order without a stop loss.

        Without an SL there is no defined worst case, so the position size cannot
        be bounded and the exposure is unbounded. This check is deliberately not
        a warning.
        """
        if request.sl is None or request.sl <= 0:
            raise ExecutionRejected(
                f"Refusing to submit {request.side} {request.symbol}: no stop "
                f"loss. Every order requires a broker-side SL."
            )

    def _check_risk(self, request: OrderRequest, risk_approved) -> None:
        if isinstance(risk_approved, bool):
            raise ExecutionRejected("a bare True is not risk approval")
        if (isinstance(risk_approved, RiskApproval) and not risk_approved.approved
                and not risk_approved.approval_ref):
            reasons = "; ".join(risk_approved.reasons) or "no reason recorded"
            raise ExecutionRejected(f"risk gate did not approve this order: {reasons}")
        if not isinstance(risk_approved, RiskApproval) or self.journal is None:
            raise ExecutionRejected("journal-backed risk and human approval required")
        try:
            decision_id = int(risk_approved.decision_id)
        except (TypeError, ValueError):
            decision_id = -1
        try:
            self.journal.consume_human_approval(
                risk_approved.approval_ref, decision_id, risk_approved.fingerprint)
        except ApprovalTokenError as exc:
            raise ExecutionRejected(str(exc)) from exc
        if request.sizing == "shadow_non_broker":
            raise ExecutionRejected("shadow_non_broker sizing requires broker re-sizing")
        if not risk_approved.approved:
            raise ExecutionRejected("risk decision was not approved")
        if order_fingerprint(request) != risk_approved.fingerprint:
            raise ExecutionRejected("order fingerprint changed; fresh approval required")

    @staticmethod
    def _check_state(state: str | None) -> None:
        """Block submission while halted.

        EMERGENCY_STOP and PAUSED both block. A live position is still closable
        in those states: closing reduces risk and must never be gated.
        """
        if state == STATE_EMERGENCY_STOP:
            raise ExecutionRejected(
                "Refusing to submit: engine is in EMERGENCY_STOP."
            )
        if state == STATE_PAUSED:
            raise ExecutionRejected("Refusing to submit: engine is PAUSED.")

    def _log(self, category: str, message: str, *, severity: str = "INFO",
             context: dict | None = None) -> None:
        """Journal helper on the base class.

        The invalidation guard needs to log from either executor, so this lives
        here rather than on LiveExecutor alone.
        """
        if self.journal is None:
            return
        try:
            self.journal.log_event(category, message, severity=severity,
                                   source="executor", context=context or {})
        except Exception:   # noqa: BLE001 - logging must not change the verdict
            pass

    def _check_invalidation(self, symbol: str) -> None:
        """Re-verify structure immediately before dispatch.

        The swing anchor can be crossed between approval and submission. Failing
        to notice would send an order into a setup that no longer exists.
        """
        if self.live_guard is None:
            return
        ok, reason = self.live_guard.verify(symbol)
        if not ok:
            self._log("executor",
                      f"live invalidation blocked {symbol}: {reason}",
                      severity="WARNING")
            raise ExecutionRejected(
                f"Refusing to submit {symbol}: {reason}")


@dataclass
class PaperExecutor(Executor):
    """Simulated fills against live quotes, positions persisted in the DB."""

    mode: str = MODE_PAPER
    journal: Journal | None = None
    gateway: Gateway | None = None
    state: str | None = None
    tick_provider: Any = None
    paper_specs: dict[str, dict] | None = None
    starting_balance: float = 10000.0
    paper_account: Any = field(default=None, init=False)
    _next_ticket: int = 9_000_000
    _positions: dict[int, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.seed_ticket_sequence()
        if self.paper_specs is not None:
            from engine.paper_account import PaperAccount
            if self.gateway is not None:
                raise ExecutionRejected("offline PAPER account cannot use a gateway")
            self.paper_account = PaperAccount(
                self.journal, self.paper_specs, self.starting_balance)
            self.journal.log_event(
                "paper", "offline PAPER account configured", source="executor",
                context={"starting_balance": self.starting_balance})

    def seed_ticket_sequence(self) -> None:
        """Start after MAX(ticket) in trades and positions.

        A restart that begins at 9_000_000 again collides with an existing
        PAPER ticket (9000001). The next mint must be strictly greater.
        """
        highest = _highest_journal_ticket(self.journal)
        self._next_ticket = max(int(self._next_ticket), highest)

    def prepare_order(self, symbol: str, side: str, volume: float, sl: float,
                      tp: float | None = None, comment: str = "",
                      entry: float | None = None,
                      sizing: str | None = None) -> OrderRequest:
        if entry is None:
            bid, ask = self._quote(symbol)
            entry = ask if side.upper() == "BUY" else bid
        if not stop_geometry_ok(side.upper(), entry, sl):
            raise ExecutionRejected("invalid stop geometry for order entry")
        return OrderRequest(symbol=symbol.upper(), side=side.upper(),
                            volume=float(volume), sl=float(sl),
                            tp=float(tp) if tp else None,
                            comment=comment or "paper", entry=float(entry),
                            sizing=sizing)

    def _quote(self, symbol: str) -> tuple[float, float]:
        if self.tick_provider is None:
            raise ExecutionRejected("PaperExecutor has no tick provider")
        tick = self.tick_provider(symbol)
        if tick is None:
            raise ExecutionRejected(f"no quote for {symbol}")
        return float(tick.bid), float(tick.ask)

    def submit(self, request: OrderRequest,
               risk_approved: RiskApproval) -> ExecutionResult:
        self._check_risk(request, risk_approved)
        self._check_sl(request)
        self._check_state(self.state)
        # Last structural check before anything is simulated or sent. Placed after
        # the state and risk gates so a blocked order reports the most specific
        # reason, but before any fill or send.
        self._check_invalidation(request.symbol)

        paper_spec = None
        if self.gateway is None and self.paper_account is not None:
            paper_spec = self.paper_account.specs.get(request.symbol)
            if paper_spec is None:
                raise ExecutionRejected(f"{request.symbol}: PAPER tick specification unavailable")
            price = request.entry
        else:
            bid, ask = self._quote(request.symbol)
            price = ask if request.side == "BUY" else bid
        if price != request.entry:
            raise ExecutionRejected("order entry changed; fresh approval required")

        self._next_ticket += 1
        ticket = self._next_ticket

        position = {
            "ticket": ticket,
            "symbol": request.symbol,
            "side": request.side,
            "volume": request.volume,
            "price_open": price,
            "price_current": price,
            "sl": request.sl,
            "tp": request.tp,
            "profit": 0.0,
            "magic": request.magic,
            "status": TRADE_OPEN,
            "ts": utc_now_iso(),
        }
        if self.journal:
            with self.journal.transaction():
                self.journal.upsert_position(
                    ticket=ticket, symbol=request.symbol, side=request.side,
                    volume=request.volume, price_open=price, price_current=price,
                    sl=request.sl, tp=request.tp, profit=0.0, magic=request.magic,
                )
                self.journal.execute(
                    "INSERT INTO trades (ticket, symbol, side, volume, entry_price, "
                    "sl, tp, status, magic, broker, ts, updated_at, "
                    "paper_tick_value, paper_tick_size) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (ticket, request.symbol, request.side, request.volume, price,
                     request.sl, request.tp, TRADE_OPEN, request.magic, "PAPER",
                     position["ts"], position["ts"],
                     paper_spec["trade_tick_value"] if paper_spec else None,
                     paper_spec["trade_tick_size"] if paper_spec else None),
                )
                if self.paper_account is not None:
                    self.paper_account.observe()
                decision_id = risk_approved.correlation_id or risk_approved.decision_id
                self.journal.log_event("trade", "paper order filled",
                                       source="executor",
                                       context={"ticket": ticket,
                                                "symbol": request.symbol,
                                                "price": price,
                                                "decision_id": decision_id})
                if decision_id:
                    self.journal.log_lifecycle(
                        Journal.LIFECYCLE_ORDER_SENT,
                        f"TEST PAPER order sent {request.symbol} "
                        f"{request.side} @{price}" if "TEST" in (request.comment or "")
                        else f"paper order sent {request.symbol} "
                        f"{request.side} @{price}",
                        decision_id=decision_id, source="executor",
                        context={"ticket": ticket, "symbol": request.symbol,
                                 "price": price})
                    self.journal.log_lifecycle(
                        Journal.LIFECYCLE_ORDER_FILLED,
                        f"paper order filled {request.symbol} ticket={ticket}",
                        decision_id=decision_id, source="executor",
                        context={"ticket": ticket, "symbol": request.symbol,
                                 "price": price})

        self._positions[ticket] = position

        return ExecutionResult(ok=True, status=TRADE_OPEN, ticket=ticket,
                               price=price, mode=MODE_PAPER,
                               message="simulated fill")

    def close(self, ticket: int, *, reason: str = "",
              decision_id: str = "") -> ExecutionResult:
        if self.paper_account is not None:
            with self.journal.transaction():
                self.paper_account._values()
                row = self.journal.query_one(
                    "SELECT p.* FROM positions p JOIN trades t ON t.ticket=p.ticket "
                    "WHERE p.ticket=? AND t.broker='PAPER' AND t.status=?",
                    (int(ticket), TRADE_OPEN))
                if row is None:
                    return ExecutionResult(ok=False, status="NOT_FOUND",
                                           ticket=int(ticket), mode=MODE_PAPER,
                                           message="no such open position")
                position = dict(row)
                price = position["price_current"]
                profit = self.paper_account.profit(position, price)
                chain_id = decision_id or _decision_id_for_ticket(self.journal, int(ticket))
                updated = self.journal.execute(
                    "UPDATE trades SET status=?, exit_price=?, updated_at=?, "
                    "paper_realized_pnl=? WHERE ticket=? AND broker='PAPER' AND status=?",
                    (TRADE_CLOSED, price, utc_now_iso(), profit, int(ticket), TRADE_OPEN))
                if updated.rowcount != 1:
                    raise ExecutionRejected("offline PAPER trade changed during close")
                self.journal.delete_position(int(ticket))
                self.paper_account.observe()
                context = {"ticket": int(ticket), "profit": profit, "price": price,
                           "reason": reason or "", "decision_id": chain_id}
                self.journal.log_event("trade", "paper position closed",
                                       source="executor", context=context)
                if chain_id:
                    self.journal.log_lifecycle(
                        Journal.LIFECYCLE_ORDER_CLOSED,
                        f"paper position closed ticket={int(ticket)} "
                        f"reason={reason or 'CLOSE'}",
                        decision_id=chain_id, source="executor", context=context)
            self._positions.pop(int(ticket), None)
            return ExecutionResult(ok=True, status=TRADE_CLOSED,
                                   ticket=int(ticket), price=price,
                                   mode=MODE_PAPER, message="simulated close")

        position = self._positions.get(int(ticket))
        if position is None and self.journal:
            rows = self.journal.query(
                "SELECT * FROM positions WHERE ticket = ?", (int(ticket),))
            position = dict(rows[0]) if rows else None
        if position is None:
            return ExecutionResult(ok=False, status="NOT_FOUND",
                                   ticket=int(ticket), mode=MODE_PAPER,
                                   message="no such open position")

        bid, ask = self._quote(position["symbol"])
        price = bid if position["side"] == "BUY" else ask
        profit = (price - position["price_open"]) * position["volume"] \
            * (1 if position["side"] == "BUY" else -1)

        if self.journal:
            chain_id = decision_id or _decision_id_for_ticket(
                self.journal, int(ticket))
            with self.journal.transaction():
                self.journal.delete_position(int(ticket))
                self.journal.execute(
                    "UPDATE trades SET status = ?, exit_price = ?, updated_at = ?, "
                    "paper_realized_pnl = ? WHERE ticket = ? AND broker = 'PAPER'",
                    (TRADE_CLOSED, price, utc_now_iso(),
                     None, int(ticket)))
                context = {"ticket": int(ticket), "profit": profit,
                           "price": price, "reason": reason or "",
                           "decision_id": chain_id}
                self.journal.log_event("trade", "paper position closed",
                                       source="executor", context=context)
                if chain_id:
                    self.journal.log_lifecycle(
                        Journal.LIFECYCLE_ORDER_CLOSED,
                        f"paper position closed ticket={int(ticket)} "
                        f"reason={reason or 'CLOSE'}",
                        decision_id=chain_id, source="executor",
                        context=context)
        self._positions.pop(int(ticket), None)

        return ExecutionResult(ok=True, status=TRADE_CLOSED,
                               ticket=int(ticket), price=price,
                               mode=MODE_PAPER, message="simulated close")

    def positions(self) -> list[dict]:
        return list(self._positions.values())

    def _closed_paper_tickets(self) -> set[int]:
        if self.journal is None:
            return set()
        rows = self.journal.query(
            "SELECT ticket FROM trades WHERE broker = 'PAPER' AND status = ?",
            (TRADE_CLOSED,),
        )
        return {int(row["ticket"]) for row in rows}

    def hydrate_from_journal(self) -> None:
        """Load open journal positions into memory after a restart.

        A PAPER trade the dashboard already closed must not be revived.
        """
        if self.journal is None:
            return
        closed = self._closed_paper_tickets()
        for row in self.journal.positions():
            ticket = int(row["ticket"])
            if ticket in closed:
                self.journal.delete_position(ticket)
                self._positions.pop(ticket, None)
                continue
            if ticket not in self._positions:
                self._positions[ticket] = dict(row)

    def on_tick(self, symbol: str) -> list[dict]:
        """Re-evaluate open positions: mark to market, honour SL and TP.

        Called each quote cycle by PAPER mode. Returns positions that closed on
        this tick.
        """
        closed: list[dict] = []
        already_closed = self._closed_paper_tickets()
        for ticket, position in list(self._positions.items()):
            if int(ticket) in already_closed:
                self._positions.pop(int(ticket), None)
                if self.journal:
                    self.journal.delete_position(int(ticket))
                continue
            if position["symbol"] != symbol:
                continue
            try:
                bid, ask = self._quote(symbol)
            except ExecutionRejected:
                continue
            price = bid if position["side"] == "BUY" else ask
            if self.paper_account is None:
                position["price_current"] = price
            if self.paper_account is not None:
                profit = self.paper_account.profit(position, price)
                with self.journal.transaction():
                    self.paper_account._values()
                    self.journal.upsert_position(
                        ticket=ticket, symbol=position["symbol"],
                        side=position["side"], volume=position["volume"],
                        price_open=position["price_open"], price_current=price,
                        sl=position["sl"], tp=position["tp"], profit=profit,
                        magic=position["magic"])
                    self.paper_account.observe()
                position["price_current"] = price
                position["profit"] = profit

            sl = position["sl"]
            tp = position["tp"]
            if position["side"] == "BUY":
                hit_sl = bool(sl) and bid <= sl
                hit_tp = bool(tp) and bid >= tp
                if sl and tp and bid <= sl and ask >= tp:
                    hit_sl = hit_tp = True
            else:
                hit_sl = bool(sl) and ask >= sl
                hit_tp = bool(tp) and ask <= tp
                if sl and tp and ask >= sl and bid <= tp:
                    hit_sl = hit_tp = True

            if hit_sl and hit_tp:
                result = self.close(ticket, reason="AMBIGUOUS_SL_TP")
                result.message = "AMBIGUOUS_SL_TP"
                closed.append({"ticket": ticket, "reason": "AMBIGUOUS_SL_TP",
                               "result": result})
            elif hit_sl or hit_tp:
                why = "SL" if hit_sl else "TP"
                result = self.close(ticket, reason=why)
                result.message = "closed on stop loss" if hit_sl else "closed on take profit"
                closed.append({"ticket": ticket, "reason": result.message,
                               "result": result})
            elif self.journal and self.paper_account is None:
                profit = (
                    self.paper_account.profit(position, price)
                    if self.paper_account is not None else
                    (price - position["price_open"]) * position["volume"]
                    * (1 if position["side"] == "BUY" else -1)
                )
                with self.journal.transaction():
                    self.journal.upsert_position(
                        ticket=ticket, symbol=position["symbol"],
                        side=position["side"], volume=position["volume"],
                        price_open=position["price_open"], price_current=price,
                        sl=position["sl"], tp=position["tp"], profit=profit,
                        magic=position["magic"],
                    )
                    if self.paper_account is not None:
                        self.paper_account.observe()
                position["price_current"] = price
                position["profit"] = profit
        return closed


@dataclass
class LiveExecutor(Executor):
    """Submits through the gateway, so reconciliation and guards apply."""

    mode: str = MODE_LIVE
    journal: Journal | None = None
    gateway: Gateway | None = None
    state: str | None = None
    live_confirmed: bool = False
    demo_boundary: DemoExecutionBoundary | None = None

    def __post_init__(self):
        if self.mode == MODE_LIVE and not self.live_confirmed:
            raise ExecutionRejected(
                "LIVE mode requires live_confirmed=True in addition to the "
                "config flag. A flag alone must never enable live trading."
            )

    def _check_demo_boundary(self) -> None:
        if self.demo_boundary is None or self.demo_boundary.gateway is not self.gateway:
            raise ExecutionRejected("DEMO boundary: missing or mismatched gateway")
        self.demo_boundary.verify()

    def prepare_order(self, symbol: str, side: str, volume: float, sl: float,
                      tp: float | None = None, comment: str = "",
                      entry: float | None = None,
                      sizing: str | None = None) -> OrderRequest:
        if entry is None:
            if self.gateway is None:
                raise ExecutionRejected("LiveExecutor has no gateway")
            tick = self.gateway.symbol_info_tick(symbol)
            if tick is None:
                raise ExecutionRejected(f"no quote for {symbol}")
            entry = tick.ask if side.upper() == "BUY" else tick.bid
        if not stop_geometry_ok(side.upper(), entry, sl):
            raise ExecutionRejected("invalid stop geometry for order entry")
        return OrderRequest(symbol=symbol.upper(), side=side.upper(),
                            volume=float(volume), sl=float(sl),
                            tp=float(tp) if tp else None,
                            comment=comment or "engine", entry=float(entry),
                            sizing=sizing)

    def submit(self, request: OrderRequest,
               risk_approved: RiskApproval) -> ExecutionResult:
        self._check_risk(request, risk_approved)
        self._check_sl(request)
        self._check_state(self.state)
        # Live re-validation immediately before dispatch. Everything above may
        # have passed on a quote that is now stale; this reads the current price
        # and refuses if the structure is gone.
        self._check_invalidation(request.symbol)

        if self.gateway is None:
            raise ExecutionRejected("LiveExecutor has no gateway")

        tick = self.gateway.symbol_info_tick(request.symbol)
        if tick is None:
            raise ExecutionRejected(f"no quote for {request.symbol}")
        price = tick.ask if request.side == "BUY" else tick.bid
        try:
            info = self.gateway.symbol_info(request.symbol)
            point = getattr(info, "point", None)
        except Exception:  # noqa: BLE001 - point optional
            point = None
        if request.entry is None or (
                entry_drift_points(request.entry, price, point) > _ENTRY_DRIFT_POINTS):
            raise ExecutionRejected(
                "order entry drifted beyond tolerance; fresh approval required")

        payload = {
            "symbol": request.symbol,
            "volume": request.volume,
            "type": request.side,
            "price": price,
            "sl": request.sl,
            "tp": request.tp or 0.0,
            "comment": request.comment,
            "magic": request.magic,
        }
        self._check_demo_boundary()
        result: OrderResult = self.gateway.send_order(payload)

        if result.must_halt and result.outcome is OrderOutcome.NOT_EXECUTED:
            return ExecutionResult(
                ok=False, status="REJECTED", mode=MODE_LIVE,
                resolution=result.resolution.value, message=result.comment,
            )
        if result.must_halt:
            self._log("executor", "order outcome UNKNOWN; halting",
                      severity="ERROR",
                      context={"symbol": request.symbol,
                               "resolution": result.resolution.value,
                               "comment": result.comment})
            return ExecutionResult(
                ok=False, status="UNKNOWN", mode=MODE_LIVE,
                resolution=result.resolution.value,
                message="order fate unknown; engine must halt and alert",
            )

        if result.ok:
            if self.journal:
                with self.journal.transaction():
                    self.journal.upsert_position(
                        ticket=result.ticket, symbol=request.symbol,
                        side=request.side, volume=request.volume,
                        price_open=price, price_current=price, sl=request.sl,
                        tp=request.tp, profit=0.0, magic=request.magic,
                    )
                    now = utc_now_iso()
                    self.journal.execute(
                        "INSERT INTO trades (ticket, symbol, side, volume, entry_price, "
                        "sl, tp, status, magic, broker, ts, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (result.ticket, request.symbol, request.side, request.volume,
                         price, request.sl, request.tp, TRADE_OPEN, request.magic,
                         "MT5", now, now),
                    )
                    self.journal.log_event(
                        "trade", "live order filled", source="executor",
                        context={"ticket": result.ticket, "symbol": request.symbol,
                                 "price": price,
                                 "decision_id": (risk_approved.correlation_id or
                                                 risk_approved.decision_id)},
                    )
            return ExecutionResult(ok=True, status=TRADE_OPEN,
                                   ticket=result.ticket, price=price,
                                   mode=MODE_LIVE, message=result.comment)

        return ExecutionResult(
            ok=False, status="REJECTED", mode=MODE_LIVE,
            resolution=result.resolution.value,
            message=f"{result.comment} (retcode={result.retcode})")

    def close(self, ticket: int) -> ExecutionResult:
        if self.gateway is None:
            raise ExecutionRejected("LiveExecutor has no gateway")
        # Closing is permitted even while halted: it reduces risk.
        self._check_demo_boundary()
        result = self.gateway.close_position(ticket)
        if result.ok and self.journal:
            with self.journal.transaction():
                self.journal.delete_position(int(ticket))
                self.journal.execute(
                    "UPDATE trades SET status = ?, updated_at = ? WHERE ticket = ?",
                    (TRADE_CLOSED, utc_now_iso(), int(ticket)))
        return ExecutionResult(
            ok=result.ok, status=TRADE_CLOSED if result.ok else "REJECTED",
            ticket=int(ticket), mode=MODE_LIVE,
            resolution=result.resolution.value, message=result.comment)


def build_executor(mode: str, *, journal=None, gateway=None, state: str | None = None,
                   tick_provider=None, live_confirmed: bool = False,
                   live_guard: "LiveGuard | None" = None,
                   demo_boundary: DemoExecutionBoundary | None = None,
                   paper_specs: dict[str, dict] | None = None,
                   starting_balance: float = 10000.0) -> Executor:
    """Construct the executor for `mode`.

    PAPER is the default and requires nothing extra. LIVE requires both the
    config flag and an explicit confirmation, so neither alone is sufficient.

    `live_guard` is forwarded to whichever executor is built. It is the same
    guard in both modes: a simulated fill into a stale structure is as wrong as
    a live one, and PAPER exists so that testing it proves something about LIVE.
    """
    if mode == MODE_PAPER:
        return PaperExecutor(journal=journal, gateway=gateway, state=state,
                             tick_provider=tick_provider, live_guard=live_guard,
                             paper_specs=paper_specs, starting_balance=starting_balance)
    if mode == MODE_LIVE:
        if not live_confirmed:
            raise ExecutionRejected(
                "Refusing to construct a LiveExecutor: live confirmation has "
                "not been supplied."
            )
        return LiveExecutor(journal=journal, gateway=gateway, state=state,
                            live_confirmed=True, live_guard=live_guard,
                            demo_boundary=demo_boundary)
    raise ExecutionRejected(f"unknown mode {mode!r}; expected PAPER or LIVE")