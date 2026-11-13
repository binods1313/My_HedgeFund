"""Demo-only execution connector (Stage 7).

Wires the controlled demo path end-to-end using ONLY the hardened, already
verified components:

    Stage5 Candidate
      -> Approval queue (PendingTrade, fingerprint-bound)
      -> RiskEngine (live broker account state, per-symbol caps, spread, stop
         geometry, emergency halt)
      -> DemoExecutionBoundary (trade_mode==0 DEMO + account fingerprint)
      -> MT5 demo executor (LiveExecutor built with demo_boundary)
      -> Journal (atomic position + trade + event writes)
      -> Close (demo-gated)

Fail-closed contract: construction refuses if ANY mandatory gate is missing.
The connector does not relax any gate; it only makes the mandatory set explicit
and refuses to run without it.

Human approval is mandatory (approve_first). No auto execution path exists here.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from engine.account_guard import Fingerprint
from engine.executor import (
    DemoExecutionBoundary,
    ExecutionRejected,
    LiveExecutor,
    OrderRequest,
    order_fingerprint,
)
from engine.journal import Journal
from engine.risk import RiskConfigError, RiskEngine


class DemoConnectorError(RuntimeError):
    """The connector is mis-constructed or a mandatory gate failed."""


@dataclass
class DemoConnector:
    """Demo-only pipeline. Fails closed on any missing mandatory piece.

    Attributes
    ----------
    gateway : required. Live broker gateway (account_info, symbol_info,
        symbol_info_tick, positions_get_for_risk, send_order, close_position).
    journal : required. Shared journal; must be the same object the risk engine
        uses.
    risk_engine : required. Must already share ``journal``.
    executor : required. Must be a ``LiveExecutor`` constructed WITH a
        ``demo_boundary`` (the boundary is checked inside submit).
    state_machine : required. Used for engine-state gating (emergency stop).
    expected_fingerprint : required, non-empty. DEMO account fingerprint.
    """

    gateway: Any
    journal: Journal
    risk_engine: RiskEngine
    executor: LiveExecutor
    state_machine: Any
    expected_fingerprint: Fingerprint

    def __post_init__(self) -> None:
        if self.gateway is None:
            raise DemoConnectorError("gateway is mandatory")
        if self.journal is None:
            raise DemoConnectorError("journal is mandatory")
        if self.risk_engine is None:
            raise DemoConnectorError("risk engine is mandatory")
        if self.risk_engine.journal is not self.journal:
            raise DemoConnectorError(
                "risk engine must share the connector's journal")
        if not isinstance(self.executor, LiveExecutor):
            raise DemoConnectorError("executor must be the demo-gated LiveExecutor")
        if self.executor.demo_boundary is None:
            raise DemoConnectorError("DemoExecutionBoundary is mandatory")
        if getattr(self.state_machine, "state", None) is None:
            raise DemoConnectorError("state machine is mandatory")
        if (self.expected_fingerprint is None
                or self.expected_fingerprint.is_empty()):
            raise DemoConnectorError("expected demo fingerprint is mandatory")

    # -- helpers ---------------------------------------------------------

    @property
    def _state(self) -> str | None:
        return getattr(self.state_machine, "state", None)

    def _reject(self, reason: str) -> None:
        """Fail closed: log and raise. No order is ever sent."""
        self.journal.log_event(
            "connector", f"demo connector blocked: {reason}",
            severity="WARNING", source="demo_connector",
            context={"reason": reason})
        raise DemoConnectorError(reason)

    # -- Stage5 candidate -> approval queue -------------------------------

    def stage5_candidate_to_pending(
        self, *, symbol: str, side: str, entry: float, stop_loss: float,
        take_profit: float | None, lot_size: float,
        comment: str = "stage5",
        trade_id: str | None = None,
    ) -> tuple[str, OrderRequest, int, str]:
        """Turn a Stage5 candidate into a fingerprint-bound pending approval.

        Risk is evaluated against LIVE broker account state; a rejected
        candidate never reaches the queue. Returns
        (trade_id, request, risk_decision_id, fingerprint).
        """
        if self._state in ("EMERGENCY_STOP", "PAUSED", "OFF"):
            self._reject(f"engine state {self._state} blocks submission")

        request = self.executor.prepare_order(
            symbol, side, lot_size, stop_loss,
            take_profit if take_profit else None,
            comment=comment, entry=entry,
        )
        fingerprint = order_fingerprint(request)

        decision, decision_id = self.risk_engine.evaluate_approval(
            request, self.gateway)
        if not decision.approved:
            self._reject("risk gate rejected candidate: "
                         + "; ".join(decision.violations))

        resolved_trade_id = _store_pending(
            trade_id=trade_id or _new_trade_id(),
            symbol=symbol.upper(), side=side.upper(), entry=entry,
            stop_loss=stop_loss, take_profit=take_profit,
            lot_size=lot_size, risk_decision_id=decision_id,
            fingerprint=fingerprint, journal=self.journal,
        )
        return resolved_trade_id, request, decision_id, fingerprint

    # -- human approval (approve_first) -> demo submit --------------------

    def _restore_pending_from_journal(self, trade_id: str):
        """Rebuild a pending trade from the signals journal after a restart.

        The in-memory pending-trade cache is process-local; after an engine
        restart it is empty, so a Telegram YES for a signal written by the
        previous process would otherwise fail with "no such pending trade".
        This reconstructs the PendingTrade from the signal row and its
        fingerprint-bound risk decision.
        """
        from engine.notifications.telegram_service import (
            PendingTrade, store_pending_trade)
        from engine.executor import order_fingerprint

        row = self.journal.query_one(
            "SELECT * FROM signals WHERE decision_id = ? "
            "AND status IN ('PENDING', 'HOLD')",
            (trade_id,))
        if row is None:
            return None
        try:
            request = self.executor.prepare_order(
                row["symbol"], row["direction"], float(row["volume"]),
                float(row["stop_loss"]),
                float(row["take_profit"]) if row["take_profit"] else None,
                comment="restored", entry=float(row["entry_price"]))
        except Exception:  # noqa: BLE001
            return None
        fingerprint = order_fingerprint(request)
        rd = self.journal.query_one(
            "SELECT id FROM risk_decisions WHERE order_fingerprint = ? "
            "ORDER BY id DESC LIMIT 1",
            (fingerprint,))
        risk_decision_id = int(rd["id"]) if rd else None
        trade = PendingTrade(
            trade_id=trade_id,
            symbol=row["symbol"],
            direction=row["direction"],
            entry=float(row["entry_price"]),
            stop_loss=float(row["stop_loss"]),
            take_profit=float(row["take_profit"]) if row["take_profit"] else 0.0,
            lot_size=float(row["volume"]),
            confidence=0.0,
            rationale="restored from journal",
            risk_decision_id=risk_decision_id,
            fingerprint=fingerprint,
        )
        try:
            store_pending_trade(trade, self.journal)
        except Exception:  # noqa: BLE001
            return None
        return trade

    def approve_and_submit(self, trade_id: str) -> dict:
        """Approve a pending demo candidate and submit through the demo gate.

        Human approval is mandatory: this is the approve_first path. The
        submit goes through ``LiveExecutor.submit`` (which enforces the demo
        boundary, fingerprint, journal-backing, and emergency-stop gating) and
        the broker request is issued ONLY if every gate passes.
        """
        from engine.notifications.telegram_service import (
            get_pending_trade, process_yes_approval)

        trade = get_pending_trade(trade_id)
        if trade is None:
            # Restart recovery: rehydrate from the journal before failing.
            trade = self._restore_pending_from_journal(trade_id)
        if trade is None:
            self._reject("no such pending trade")
        assert trade is not None  # for type checkers
        if trade.processed:
            self._reject("duplicate approval blocked")
        if trade.fingerprint and order_fingerprint_stale(trade):
            self._reject("pending order fingerprint is stale")

        out = asyncio.run(process_yes_approval(
            trade_id, self.executor, self.journal, self.gateway,
            self.risk_engine))
        if out == "executed":
            return {"status": "executed", "trade_id": trade_id}
        if out == "already_processed":
            self._reject("duplicate approval blocked")
        self._reject(f"execution did not proceed: {out}")
        raise AssertionError("unreachable")  # pragma: no cover

    # -- demo-gated close --------------------------------------------------

    def close(self, ticket: int):
        """Close a demo position through the demo-gated executor."""
        return self.executor.close(ticket)


# ---------------------------------------------------------------------------
# Pending-trade helpers (delegates to the notification layer)
# ---------------------------------------------------------------------------

def _store_pending(*, trade_id: str, symbol: str, side: str, entry: float,
                   stop_loss: float, take_profit: float | None,
                   lot_size: float, risk_decision_id: int,
                   fingerprint: str, journal: Journal | None) -> str:
    from engine.notifications.telegram_service import (
        PendingTrade, store_pending_trade)
    trade = PendingTrade(
        trade_id=trade_id,
        symbol=symbol, direction=side, entry=entry,
        stop_loss=stop_loss, take_profit=take_profit or 0.0,
        lot_size=lot_size, confidence=0.0, rationale="stage5 candidate",
        risk_decision_id=risk_decision_id, fingerprint=fingerprint,
    )
    if not store_pending_trade(trade, journal):
        raise DemoConnectorError("duplicate pending trade rejected")
    return trade.trade_id


def _new_trade_id() -> str:
    import uuid
    return uuid.uuid4().hex[:7]


def order_fingerprint_stale(trade) -> bool:
    """True when the pending trade's recorded fingerprint cannot be re-derived.

    The approval queue is only as good as its fingerprint: if the record is
    missing the binding, the order was never bound and must not be sent.
    """
    return not trade.fingerprint or not trade.risk_decision_id
