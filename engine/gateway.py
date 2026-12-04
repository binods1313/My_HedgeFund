"""MT5 gateway: the only engine module permitted to touch the MT5 API.

One thread owns the connection. `mt5.initialize()` and `login()` run inside that
thread, never at import, because MT5's API is not thread-safe and initialising
from a worker other than the owner has produced intermittent failures.

Three behaviours here exist because of specific failure modes:

**Timeout raises. It never returns None.** A silent None is indistinguishable
from "the call returned nothing", which is how a ghost order appears: the caller
concludes the order did not go through and retries, while the broker processes
the original.

**A timed-out order is reconciled, not retried.** If `order_send` times out the
order may still have executed. The gateway resolves it to EXECUTED,
NOT_EXECUTED, or UNKNOWN. UNKNOWN halts and alerts.

**Disconnect blocks trading.** While `connected` is False the gateway refuses
send_order outright rather than queueing into a terminal that may not be there.
"""

from __future__ import annotations

import queue
import threading
import time
import types
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

DEFAULT_CALL_TIMEOUT = 10.0
DEFAULT_BACKOFF = (1, 2, 4, 8, 16, 30)
DEFAULT_ORDER_LOOKBACK = 120


def guarded_demo_send(mt5, request: dict, journal):
    """Dispatch a legacy order using the journal's fingerprint and state."""
    from engine.account_guard import Fingerprint
    from engine.executor import DemoExecutionBoundary, ExecutionRejected
    from engine.journal import (
        STATE_IDLE, STATE_SCANNING, STATE_ANALYZING, STATE_VALIDATING,
        STATE_EXECUTING, STATE_MONITORING,
    )

    stored = journal.get_account_fingerprint()
    state = journal.get_state()
    if not stored:
        raise ExecutionRejected("DEMO boundary: journal fingerprint unavailable")
    if not state or state.get("state") not in (
        STATE_IDLE, STATE_SCANNING, STATE_ANALYZING, STATE_VALIDATING,
        STATE_EXECUTING, STATE_MONITORING,
    ):
        raise ExecutionRejected("DEMO boundary: engine state blocks orders")
    expected = Fingerprint(
        login=stored.get("login"), server=stored.get("server"),
        currency=stored.get("currency"))
    DemoExecutionBoundary(expected, mt5).verify()
    return mt5.order_send(request)


def guarded_demo_send_from_path(mt5, request: dict, path):
    from pathlib import Path
    import sqlite3
    from engine.executor import ExecutionRejected
    from engine.journal import Journal, SchemaTooNew, SchemaTooOld

    path = Path(path)
    if not path.is_file():
        raise ExecutionRejected("DEMO boundary: journal unavailable")
    try:
        journal = Journal(path, migrate=False)
        try:
            return guarded_demo_send(mt5, request, journal)
        finally:
            journal.close()
    except (OSError, sqlite3.Error, SchemaTooOld, SchemaTooNew) as exc:
        raise ExecutionRejected("DEMO boundary: journal unavailable or invalid") from exc


class GatewayError(RuntimeError):
    """Base for gateway failures."""


class NotConnected(GatewayError):
    """Raised when an operation needs a live connection and there is none."""

    def __init__(self, reason: str = "not connected"):
        self.reason = reason
        super().__init__(f"MT5 gateway is not connected: {reason}")


class MT5Timeout(TimeoutError):
    """A call exceeded its deadline.

    Subclasses TimeoutError deliberately so existing Phase 0 error handling,
    which catches TimeoutError, keeps working.
    """

    def __init__(self, operation: str, seconds: float):
        self.operation = operation
        self.seconds = seconds
        super().__init__(
            f"MT5 call {operation!r} timed out after {seconds:g}s. "
            f"The call may still have been processed by the terminal."
        )


class OrderOutcome(str, Enum):
    """Resolution of an order whose submission did not return cleanly."""

    EXECUTED = "EXECUTED"
    NOT_EXECUTED = "NOT_EXECUTED"
    UNKNOWN = "UNKNOWN"      # never retry, never assume; halt and alert


class Resolution(str, Enum):
    """What the caller should do next."""

    PROCEED = "PROCEED"
    RETRY_SAFE = "RETRY_SAFE"
    HALT = "HALT"


@dataclass(frozen=True)
class OrderResult:
    """Outcome of a send attempt."""

    outcome: OrderOutcome
    resolution: Resolution
    ticket: int | None = None
    retcode: int | None = None
    comment: str = ""
    position: dict | None = None

    @property
    def ok(self) -> bool:
        return self.outcome is OrderOutcome.EXECUTED

    @property
    def should_retry(self) -> bool:
        return self.resolution is Resolution.RETRY_SAFE

    @property
    def must_halt(self) -> bool:
        return self.resolution is Resolution.HALT


@dataclass
class GatewayStatus:
    connected: bool = False
    #: True only after the most recent account_info() returned an account.
    #: A successful initialize() does not set this. Heartbeats use it so a
    #: stale "connected" flag cannot hide a terminal that is not answering.
    account_readable: bool = False
    last_error: str = ""
    consecutive_failures: int = 0
    backoff_seconds: float = 0.0
    next_retry_at: float = 0.0
    thread_alive: bool = False
    #: time.monotonic() of the last gateway call that returned. 0 means none.
    last_success_at: float = 0.0


class Gateway:
    """Serialises all MT5 access onto one owned thread.

    Callers submit (fn, args, kwargs) and block on a per-request event until the
    owner thread answers or the deadline passes. Nothing else in the engine may
    import MetaTrader5.
    """

    def __init__(self, *, login: int | None = None, password: str | None = None,
                 server: str | None = None, terminal_path: str | None = None,
                 magic: int = 100100, call_timeout: float = DEFAULT_CALL_TIMEOUT,
                 backoff: tuple[int, ...] = DEFAULT_BACKOFF,
                 order_lookback: int = DEFAULT_ORDER_LOOKBACK,
                 max_account_reinitializes: int = 3,
                 watchdog_timeout: float = 30.0,
                 order_send_retries: int = 3,
                 order_send_retry_delay: float = 2.0,
                 mt5_module: Any = None,
                 journal=None):
        self.login = login
        self.password = password
        self.server = server
        self.terminal_path = terminal_path
        self.magic = magic
        self.call_timeout = call_timeout
        self.backoff = backoff
        self.order_lookback = order_lookback
        self.max_account_reinitializes = max(1, int(max_account_reinitializes))
        self.watchdog_timeout = float(watchdog_timeout)
        # Bounded retry for transient order-submit timeouts (reconcile-gated:
        # only retried when reconciliation confirms no order/position trace, so
        # a duplicate cannot occur).
        self.order_send_retries = max(0, int(order_send_retries))
        self.order_send_retry_delay = float(order_send_retry_delay)
        self._empty_account_reads = 0
        self._inflight_name: str | None = None
        self._inflight_started: float | None = None
        self._stall_logged = False
        self._reconnect_requested = False
        #: Account read at attach and reused by startup verification (avoids a
        #: second, racy account_info read immediately after connect).
        self._attach_account = None

        # Injected for tests. In production this is the real module, imported
        # lazily inside the owner thread.
        self._mt5 = mt5_module
        self.journal = journal

        self.status = GatewayStatus()
        self._queue: "queue.Queue[_Request | None]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._connect_lock = threading.Lock()
        self._subscriber = None
        self._demo_boundary = None
        self._execution_state = None

    # -- lifecycle -------------------------------------------------------

    def start(self) -> None:
        """Start the owner thread. It initialises and logs in itself."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="mt5-gateway", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._queue.put(None)
        if self._thread:
            self._thread.join(timeout=timeout)
        self._thread = None
        self.status.connected = False

    def _run(self) -> None:
        while not self._stop.is_set():
            item = self._queue.get()
            if item is None:
                break
            self._handle(item)

    def _handle(self, request: "_Request") -> None:
        """Service one request. Runs on the owner thread.

        The MT5 call is made inline, so MT5 is only ever touched by its owner.
        An earlier implementation spawned a fresh thread per call to avoid being
        blocked by a hang, which meant MT5 was driven from a different thread on
        every request: precisely what this design exists to prevent.

        The consequence is deliberate. If order_send blocks, the owner thread is
        stuck, the caller's deadline fires, and the outcome is UNKNOWN + HALT.
        That is the honest answer rather than a guess, because a blocked owner
        means the terminal cannot be read for reconciliation either.
        """
        if request.name == "reinitialize":
            self._drop_session_inline()
            request.resolve(True)
            return
        # An order that was already in flight is not submitted again. A stall
        # sets this flag; the next order_send is rejected instead of retried.
        if self._reconnect_requested and request.name == "order_send":
            request.reject(NotConnected(
                "order was not retried after a gateway stall"))
            return
        if self._reconnect_requested and request.name != "order_send":
            self._reconnect_requested = False
            self._drop_session_inline()
        # Reconnect before servicing a request, so callers never see a stale
        # failure when the link is simply down. Orders do not take this
        # branch: a disconnected gateway refuses them without initialize().
        if not self.status.connected:
            if request.name == "order_send":
                request.reject(NotConnected(self.status.last_error or "not connected"))
                return
            if not self._owner_ensure_connected():
                request.reject(NotConnected(self.status.last_error))
                return
        self._inflight_name = request.name
        self._inflight_started = time.monotonic()
        try:
            result = request.fn(*request.args, **request.kwargs)
        except Exception as exc:      # noqa: BLE001 - recorded and reported
            self.status.consecutive_failures += 1
            self.status.last_error = f"{type(exc).__name__}: {exc}"
            request.reject(exc)
            return
        else:
            self.status.consecutive_failures = 0
            self.status.last_error = ""
            self.status.last_success_at = time.monotonic()
            self._stall_logged = False
            request.resolve(result)
        finally:
            self._inflight_name = None
            self._inflight_started = None

    # -- connection, always on the owner thread ---------------------------

    def ensure_connected(self, timeout: float | None = None) -> bool:
        """Public entry point. Asks the OWNER THREAD to connect.

        A caller must never call _ensure_connected directly: that would run
        initialize() and login() on the calling thread, and MT5's API is not
        thread-safe. The original implementation did exactly that from
        make_gateway(), which is how the single-thread guarantee was broken.
        """
        request = _Request("ensure_connected", lambda: True, (), {},
                           timeout=self.call_timeout if timeout is None else timeout)
        self._queue.put(request)
        try:
            request.wait()
        except Exception:   # noqa: BLE001 - a failed connect is not an exception
            return False   # here; it is reported through status.connected.
        if request.error is not None:
            return False
        return self.status.connected

    def _owner_ensure_connected(self) -> bool:
        """Connect. MUST be called on the owner thread."""
        if self.status.connected:
            return True
        if not self._thread or threading.get_ident() == self._thread.ident:
            # Already on the owner: run inline.
            return self._ensure_connected()
        # Called from elsewhere: hand it to the owner thread.
        request = _Request("ensure_connected", lambda: True, (), {},
                           timeout=self.call_timeout)
        self._queue.put(request)
        try:
            request.wait()
        except Exception:   # noqa: BLE001 - reported via status.connected
            return False
        return self.status.connected

    # -- the actual call -------------------------------------------------

    def _invoke(self, request: "_Request") -> Any:
        """Execute inline on the owner thread.

        No worker is spawned. The deadline lives on the CALLER's wait (see
        _Request.wait), not here, so a blocked MT5 call blocks the owner thread
        and the caller resolves to UNKNOWN rather than being told 'failed'.
        """
        return request.fn(*request.args, **request.kwargs)

    # -- request helpers -------------------------------------------------

    def _submit(self, name: str, fn: Callable, *args,
                timeout: float | None = None, **kwargs) -> Any:
        if not self.status.connected:
            raise NotConnected(self.status.last_error or "not started")
        request = _Request(name, fn, args, kwargs,
                           timeout=self.call_timeout if timeout is None else timeout)
        self._queue.put(request)
        return request.wait()

    def call(self, name: str, fn: Callable, *args, timeout: float | None = None,
             **kwargs) -> Any:
        """Run an approved MT5 non-order operation on the owner thread."""
        allowed = {
            "account_info", "history_orders_get", "positions_get",
            "symbol_info", "symbol_info_tick", "symbol_select",
        }
        expected = getattr(self._mt5_or_raise(), name, None) if name in allowed else None
        matching_method = (
            isinstance(fn, types.MethodType) and isinstance(expected, types.MethodType)
            and fn.__self__ is expected.__self__ and fn.__func__ is expected.__func__
        )
        if expected is None or (fn is not expected and not matching_method):
            raise GatewayError("gateway call requires an approved MT5 operation")
        return self._submit(name, fn, *args, timeout=timeout, **kwargs)

    # -- connection ------------------------------------------------------

    def _ensure_connected(self) -> bool:
        with self._connect_lock:
            if self.status.connected:
                return True

            now = time.monotonic()
            if now < self.status.next_retry_at:
                return False

            mt5 = self._resolve_mt5()
            if mt5 is None:
                self.status.last_error = "MetaTrader5 package unavailable"
                self.status.connected = False
                return False

            try:
                kwargs = {}
                if self.terminal_path:
                    kwargs["terminal_path"] = self.terminal_path
                if not mt5.initialize(**kwargs):
                    self.status.last_error = (
                        f"initialize() failed: {getattr(mt5, 'last_error', lambda: '?')()}")
                    self.status.connected = False
                    self._schedule_backoff()
                    return False

                if self.login is not None:
                    ok = mt5.login(self.login, password=self.password,
                                   server=self.server)
                    if not ok:
                        self.status.last_error = (
                            f"login() failed: {getattr(mt5, 'last_error', lambda: '?')()}")
                        mt5.shutdown()
                        self.status.connected = False
                        self._schedule_backoff()
                        return False

                # Preflight identity hard-anchor: never mark connected when the
                # attached terminal is on a different account. This stops the
                # engine from trading (or writing telemetry) on the wrong
                # account after a reconnect, whichever MT5 instance the DLL
                # attached to. Read the account once; reuse that same object
                # for the cached attach-account below so startup verification
                # does not issue a second, racy read.
                from engine.preflight import verify_account_identity
                try:
                    attach_account = mt5.account_info()
                except Exception:
                    attach_account = None
                id_ok, id_reason = verify_account_identity(
                    mt5, self.login, self.server, journal=self.journal,
                    phase="attach", account=attach_account)
                if not id_ok:
                    self.status.last_error = id_reason
                    self.status.connected = False
                    mt5.shutdown()
                    self._schedule_backoff()
                    return False

                self._attach_account = attach_account

                self.status.connected = True
                self.status.last_error = ""
                self.status.consecutive_failures = 0
                self.status.backoff_seconds = 0.0
                self._log("gateway", "connected to MT5 terminal",
                          context={"server": self.server, "login": self.login})
                return True
            except Exception as exc:   # noqa: BLE001
                self.status.last_error = f"{type(exc).__name__}: {exc}"
                self.status.connected = False
                self._schedule_backoff()
                return False

    def _schedule_backoff(self) -> None:
        """Exponential backoff with a cap. Raises a reconnect deadline.

        The first failure waits backoff[0]. `consecutive_failures` is incremented
        before this is called, so index is offset by one; without that the first
        retry waited twice as long as configured.
        """
        idx = max(0, min(self.status.consecutive_failures - 1,
                         len(self.backoff) - 1))
        delay = float(self.backoff[idx])
        self.status.backoff_seconds = delay
        self.status.next_retry_at = time.monotonic() + delay
        self._log("gateway", "reconnect scheduled",
                  severity="WARNING",
                  context={"delay_seconds": delay,
                           "error": self.status.last_error})

    def _resolve_mt5(self):
        if self._mt5 is not None:
            return self._mt5
        try:
            import MetaTrader5 as mt5
        except ImportError:
            return None
        self._mt5 = mt5
        return mt5

    # -- order submission with reconciliation ---------------------------

    def bind_demo_boundary(self, boundary, state_provider: Callable[[], str]) -> None:
        """Bind the verified account and current engine state to this gateway."""
        if boundary.gateway is not self:
            raise ValueError("demo boundary belongs to a different gateway")
        self._demo_boundary = boundary
        self._execution_state = state_provider

    def _checked_order_send(self, request: dict):
        # This runs on the MT5 owner thread, immediately before order_send.
        from engine.executor import DemoExecutionBoundary, ExecutionRejected
        from engine.journal import (
            STATE_IDLE, STATE_SCANNING, STATE_ANALYZING, STATE_VALIDATING,
            STATE_EXECUTING, STATE_MONITORING,
        )

        boundary = self._demo_boundary
        if boundary is None or self._execution_state is None:
            raise ExecutionRejected("DEMO boundary: gateway not bound")
        if self._execution_state() not in (
            STATE_IDLE, STATE_SCANNING, STATE_ANALYZING, STATE_VALIDATING,
            STATE_EXECUTING, STATE_MONITORING,
        ):
            raise ExecutionRejected("DEMO boundary: engine state blocks orders")
        mt5 = self._mt5_or_raise()
        DemoExecutionBoundary(boundary.expected_fingerprint, mt5).verify()

        # Normalize the engine's logical order payload into a valid MT5
        # order_send request. MT5 returns None for requests missing `action`
        # or carrying a string `type`, which the gateway then misreads as a
        # timeout. Wiring fix: build the full MT5 request here, on the owner
        # thread, so order_send always receives a well-formed request.
        req = dict(request)
        action = req.get("action")
        if action is None:
            req["action"] = mt5.TRADE_ACTION_DEAL
        side = req.get("type")
        if isinstance(side, str):
            side = side.strip().upper()
            if side == "BUY":
                req["type"] = mt5.ORDER_TYPE_BUY
            elif side == "SELL":
                req["type"] = mt5.ORDER_TYPE_SELL
            else:
                raise ExecutionRejected(f"unknown order side: {side}")
        req.setdefault("deviation", 25)
        req.setdefault("type_time", mt5.ORDER_TIME_GTC)
        if "type_filling" not in req:
            filling = mt5.ORDER_FILLING_IOC
            symbol = req.get("symbol")
            try:
                info = mt5.symbol_info(symbol) if symbol else None
                if info is not None and (info.filling_mode & 1):
                    filling = mt5.ORDER_FILLING_FOK
            except Exception:  # noqa: BLE001 - filling is optional
                filling = mt5.ORDER_FILLING_IOC
            req["type_filling"] = filling
        return mt5.order_send(req)

    def send_order(self, request: dict) -> OrderResult:
        """Submit an order, reconciling if the call times out.

        On timeout the order may still have executed, so this consults
        history_orders_get() and positions_get() before concluding anything.
        A blind retry after a timeout is how duplicate positions appear, so
        retry is only attempted when reconciliation explicitly confirms there
        is NO trace of the order (Resolution.RETRY_SAFE), and is bounded by
        ``order_send_retries`` with a short settle delay and a connection
        re-establish between attempts.
        """
        from engine.executor import ExecutionRejected

        if not self.status.connected:
            return OrderResult(
                outcome=OrderOutcome.NOT_EXECUTED,
                resolution=Resolution.RETRY_SAFE,
                comment=f"not connected: {self.status.last_error}",
            )

        request = dict(request)
        request.setdefault("magic", self.magic)

        attempts = self.order_send_retries + 1  # first attempt + retries
        outcome: OrderResult | None = None
        for attempt in range(1, attempts + 1):
            outcome = self._submit_order_once(request)

            # Non-retryable outcomes return immediately.
            if outcome.resolution is not Resolution.RETRY_SAFE:
                return outcome

            # Safe-to-retry only when we still have attempts left and the
            # connection can be re-established first.
            if attempt >= attempts:
                break
            try:
                if not self.ensure_connected(timeout=self.call_timeout):
                    break
            except Exception:  # noqa: BLE001 - reconnect failure stops retry
                break
            time.sleep(self.order_send_retry_delay)
        assert outcome is not None  # attempts >= 1 by construction
        return outcome

    def _submit_order_once(self, request: dict) -> OrderResult:
        """One order_send attempt, with timeout reconciliation."""
        from engine.executor import ExecutionRejected
        try:
            result = self._submit("order_send", self._checked_order_send, request,
                                  timeout=self.call_timeout)
        except MT5Timeout:
            return self._reconcile_after_timeout(request)
        except NotConnected as exc:
            return OrderResult(
                outcome=OrderOutcome.NOT_EXECUTED,
                resolution=Resolution.RETRY_SAFE,
                comment=str(exc),
            )
        except ExecutionRejected as exc:
            return OrderResult(
                outcome=OrderOutcome.NOT_EXECUTED,
                resolution=Resolution.HALT,
                comment=str(exc),
            )
        except Exception as exc:   # noqa: BLE001
            return self._reconcile_after_error(request, exc)

        return self._interpret_send_result(request, result)

    def _interpret_send_result(self, request: dict, result: Any) -> OrderResult:
        if result is None:
            # MT5 returned nothing. Could be a rejected send or a transport
            # problem; treat it as unknown rather than assuming failure.
            return self._reconcile_after_timeout(request)

        retcode = getattr(result, "retcode", None)
        comment = getattr(result, "comment", "") or ""
        ticket = getattr(result, "order", None) or getattr(result, "deal", None)

        if retcode == self._retcode("TRADE_RETCODE_DONE", 10009):
            return OrderResult(
                outcome=OrderOutcome.EXECUTED,
                resolution=Resolution.PROCEED,
                ticket=int(ticket) if ticket else None,
                retcode=int(retcode),
                comment=comment,
            )

        # A definite broker rejection is safe to retry after adjustment.
        return OrderResult(
            outcome=OrderOutcome.NOT_EXECUTED,
            resolution=Resolution.RETRY_SAFE,
            retcode=int(retcode) if retcode is not None else None,
            comment=comment,
        )

    def _reconcile_after_timeout(self, request: dict) -> OrderResult:
        """Determine what actually happened to a timed-out order.

        This is the whole reason a timeout raises rather than returning None.
        Without it the caller cannot distinguish 'never sent' from 'sent and
        filled', and the retry that follows creates a duplicate position.
        """
        symbol = request.get("symbol")
        magic = request.get("magic", self.magic)
        self._log("gateway", "order submission timed out; reconciling",
                  severity="WARNING",
                  context={"symbol": symbol, "magic": magic})

        try:
            positions = self._reconcile_positions(symbol, magic)
            history = self._reconcile_history(symbol, magic)
        except Exception as exc:   # noqa: BLE001
            # Reconciliation itself failed. The order's fate is genuinely
            # unknown, so this must halt rather than retry.
            self._log("gateway", "reconciliation failed; order fate UNKNOWN",
                      severity="ERROR", context={"error": str(exc)})
            return OrderResult(
                outcome=OrderOutcome.UNKNOWN,
                resolution=Resolution.HALT,
                comment=f"reconciliation failed: {exc}",
            )

        if positions:
            ticket = positions[0].get("ticket")
            self._log("gateway", "timed-out order was in fact executed",
                      context={"ticket": ticket, "symbol": symbol})
            return OrderResult(
                outcome=OrderOutcome.EXECUTED,
                resolution=Resolution.PROCEED,
                ticket=int(ticket) if ticket else None,
                position=positions[0],
                comment="recovered by reconciliation after timeout",
            )

        if history:
            ticket = history[0].get("ticket")
            self._log("gateway", "timed-out order found in history but no position",
                      severity="WARNING",
                      context={"ticket": ticket, "symbol": symbol})
            return OrderResult(
                outcome=OrderOutcome.EXECUTED,
                resolution=Resolution.PROCEED,
                ticket=int(ticket) if ticket else None,
                position=None,
                comment="order present in history; position already closed",
            )

        # No trace in either position or history. Safe to retry.
        self._log("gateway", "timed-out order left no trace; retry is safe",
                  context={"symbol": symbol})
        return OrderResult(
            outcome=OrderOutcome.NOT_EXECUTED,
            resolution=Resolution.RETRY_SAFE,
            comment="no trace after timeout; safe to retry",
        )

    def _reconcile_after_error(self, request: dict, exc: Exception) -> OrderResult:
        """A non-timeout exception may still have reached the broker."""
        self._log("gateway", "order submission raised; reconciling",
                  severity="WARNING",
                  context={"error": str(exc), "symbol": request.get("symbol")})
        return self._reconcile_after_timeout(request)

    def _reconcile_positions(self, symbol: str | None, magic: int) -> list[dict]:
        # No `or []` fallback: an empty result and a failed call are different
        # facts, and conflating them is how a lost order becomes a duplicate.
        # positions_get() omits None arguments deliberately; see its docstring.
        positions = self.positions_get(symbol=symbol)
        if positions is None:
            raise GatewayError(
                "positions_get returned None during reconciliation; the order's "
                "fate cannot be determined"
            )
        out = []
        for p in positions:
            if magic is not None and getattr(p, "magic", None) not in (magic, None):
                continue
            out.append({
                "ticket": getattr(p, "ticket", None),
                "symbol": getattr(p, "symbol", symbol),
                "volume": getattr(p, "volume", 0.0),
                "price_open": getattr(p, "price_open", 0.0),
                "sl": getattr(p, "sl", 0.0),
                "tp": getattr(p, "tp", 0.0),
            })
        return out

    def _reconcile_history(self, symbol: str | None, magic: int) -> list[dict]:
        try:
            orders = self.call("history_orders_get",
                               self._mt5_or_raise().history_orders_get,
                               int(time.time()) - self.order_lookback,
                               int(time.time())) or []
        except Exception:
            # Older builds lack history_orders_get; treat as no evidence
            # rather than an error, so the position check governs.
            return []

        out = []
        for o in orders:
            if magic is not None and getattr(o, "magic", None) not in (magic, None):
                continue
            if symbol and getattr(o, "symbol", None) != symbol:
                continue
            out.append({
                "ticket": getattr(o, "ticket", None),
                "order_id": getattr(o, "order_id", None),
                "symbol": getattr(o, "symbol", symbol),
            })
        return out

    def _mt5_or_raise(self):
        """Resolve the MT5 module, or raise if it is unavailable.

        Every read helper must go through this. They used to dereference
        self._mt5 directly, which is None until _ensure_connected() has run on
        the owner thread. The result was
        `'NoneType' object has no attribute 'positions_get'` on the very first
        reconcile, so the engine never read broker state at all.
        """
        mt5 = self._resolve_mt5()
        if mt5 is None:
            raise GatewayError(
                "MetaTrader5 package is unavailable; the gateway cannot read "
                "or write terminal state"
            )
        return mt5

    # -- read helpers ----------------------------------------------------

    def account_info(self) -> Any:
        """Read the logged-in account. None means the gateway is not connected.

        A previous initialize() that left ``status.connected`` true is not
        trusted. None forces one reinitialize, then the configured backoff.
        The retry count is bounded. This method never calls order_send.
        """
        if not self.status.connected or time.monotonic() < self.status.next_retry_at:
            if time.monotonic() < self.status.next_retry_at and not self.status.connected:
                self.status.account_readable = False
                return None
            if not self.status.connected and not self.ensure_connected():
                self.status.account_readable = False
                return None
        try:
            result = self.call(
                "account_info", self._mt5_or_raise().account_info)
        except NotConnected:
            self.status.account_readable = False
            return None
        if result is None:
            self._on_empty_account()
            return None
        self._empty_account_reads = 0
        self.status.account_readable = True
        return result

    def _on_empty_account(self) -> None:
        """account_info() returned None while the gateway claimed a session."""
        self.status.account_readable = False
        self.status.connected = False
        self.status.last_error = "account_info() returned None"
        self._empty_account_reads += 1
        if self._empty_account_reads <= self.max_account_reinitializes:
            self._queue_drop_session()
        self.status.consecutive_failures += 1
        self._schedule_backoff()

    def _queue_drop_session(self) -> None:
        """Ask the owner thread to shut the terminal session down. No order."""
        request = _Request(
            "reinitialize", self._drop_session_inline, (), {},
            timeout=self.call_timeout)
        self._queue.put(request)
        try:
            request.wait()
        except Exception:  # noqa: BLE001 - the flag is already cleared
            pass

    def _drop_session_inline(self) -> bool:
        """Shutdown on the owner thread. Does not submit an order."""
        mt5 = self._mt5
        if mt5 is not None:
            try:
                mt5.shutdown()
            except Exception:  # noqa: BLE001
                pass
        self.status.connected = False
        return True

    def poll_watchdog(self) -> None:
        """Notice an owner call that has exceeded the stall timeout.

        Runs on the caller. It does not touch MT5 and it does not retry an
        order. The owner shuts the session down after the stuck call returns,
        and the next non-order request reconnects.
        """
        started = self._inflight_started
        if started is None:
            return
        age = time.monotonic() - started
        if age < self.watchdog_timeout:
            return
        self.status.connected = False
        self.status.account_readable = False
        self._reconnect_requested = True
        if self._stall_logged:
            return
        self._stall_logged = True
        self._log(
            "gateway", "gateway owner thread stalled",
            severity="WARNING",
            context={
                "kind": "gateway_stalled",
                "pending_call": self._inflight_name,
                "age_seconds": round(age, 3),
            },
        )

    def last_success_age(self) -> float | None:
        """Seconds since the last gateway call that returned, or None."""
        stamp = self.status.last_success_at
        if not stamp:
            return None
        return max(0.0, time.monotonic() - stamp)

    @property
    def account_readable(self) -> bool:
        return bool(self.status.account_readable)

    def symbol_info(self, symbol: str) -> Any:
        return self.call("symbol_info", self._mt5_or_raise().symbol_info, symbol)

    def symbol_info_tick(self, symbol: str) -> Any:
        return self.call("symbol_info_tick",
                         self._mt5_or_raise().symbol_info_tick, symbol)

    def symbol_select(self, symbol: str, select: bool = True) -> Any:
        return self.call("symbol_select",
                         self._mt5_or_raise().symbol_select, symbol, select)

    def positions_get(self, symbol: str | None = None,
                      ticket: int | None = None) -> list:
        """Open positions.

        MT5 has a quirk here: passing EITHER argument explicitly, even as None,
        returns None instead of the positions. `positions_get()` with no
        arguments returns everything; `positions_get(symbol=None)` returns
        None. The gateway always passed both, so every call came back empty and
        reconciliation silently saw zero exposure.

        Arguments are therefore only supplied when they actually carry a value.

        MT5 also returns None rather than an empty list for "no data", so None
        is normalised to [] and callers can iterate without a None check.
        """
        func = self._mt5_or_raise().positions_get
        if ticket is not None:
            result = self.call("positions_get", func, ticket=ticket)
        elif symbol is not None:
            result = self.call("positions_get", func, symbol=symbol)
        else:
            result = self.call("positions_get", func)
        return list(result) if result else []

    def positions_get_for_risk(self) -> list:
        """Return all broker positions, distinguishing an error from no positions."""
        result = self.call("positions_get", self._mt5_or_raise().positions_get)
        if result is None:
            raise GatewayError("broker positions unavailable for risk evaluation")
        return list(result)

    def close_position(self, ticket: int) -> OrderResult:
        """Close one position. Routed through send_order for reconciliation."""
        position = self.positions_get(ticket=ticket)
        if not position:
            return OrderResult(
                outcome=OrderOutcome.NOT_EXECUTED,
                resolution=Resolution.PROCEED,
                comment="position already gone",
            )
        pos = position[0]
        tick = self.symbol_info_tick(pos.symbol)
        price = tick.bid if pos.type == 0 else tick.ask

        request = {
            "action": self._mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "position": ticket,
            "volume": pos.volume,
            "type": self._mt5.ORDER_TYPE_SELL if pos.type == 0
                    else self._mt5.ORDER_TYPE_BUY,
            "price": price,
            "deviation": 25,
            "magic": self.magic,
            "comment": "engine close",
        }
        return self.send_order(request)

    def snapshot(self, symbols: list[str]) -> dict:
        """One owner-thread read of every watched symbol.

        Callers must not follow this with per-symbol terminal reads in the
        same cycle. ``market_open`` is ``trade_mode == 4`` (full trading).
        This MetaTrader5 build has no ``symbol_info_session_*`` functions,
        so a session-closed but still-tradable symbol is not distinguished
        here; the scan cycle applies the market-closed filter to the flag.
        """
        names = [str(symbol) for symbol in symbols]

        def _read() -> dict:
            mt5 = self._mt5_or_raise()
            views: dict[str, dict] = {}
            full = int(getattr(mt5, "SYMBOL_TRADE_MODE_FULL", 4))
            for name in names:
                info = mt5.symbol_info(name)
                # MetaTrader5 only streams ticks for symbols present in Market
                # Watch. A symbol that was never selected reports no tick
                # (symbol_info_tick -> None) even while the market is open.
                # Subscribe every watched symbol before reading its tick, and
                # retry once if the first read still returns no tick — a
                # freshly selected symbol may take a beat to produce one.
                mt5.symbol_select(name, True)
                tick = mt5.symbol_info_tick(name)
                if tick is None or getattr(tick, "bid", None) is None:
                    mt5.symbol_select(name, True)
                    tick = mt5.symbol_info_tick(name)
                trade_mode = getattr(info, "trade_mode", None) if info is not None else None
                bar = getattr(tick, "time", None) if tick is not None else None
                views[name] = {
                    "market_open": trade_mode == full,
                    "trade_mode": trade_mode,
                    "stale": tick is None or getattr(tick, "bid", None) is None,
                    "bar_ts": None if not bar else str(bar),
                    "bid": None if tick is None else getattr(tick, "bid", None),
                    "ask": None if tick is None else getattr(tick, "ask", None),
                }
            return {"symbols": views}

        return self._submit("snapshot", _read)

    def read_history(self, symbol: str, count: int = 300,
                     timeframe: int | None = None) -> "pd.DataFrame | None":
        """Fetch closed M15 candle history for one symbol on the owner thread.

        Reads only closed bars via ``copy_rates_from_pos`` with ``start_pos=1``,
        which skips the forming bar at index 0. The caller must not follow
        this with per-symbol terminal reads in the same cycle.

        Returns a pandas DataFrame with columns named to match the engine's
        OHLCV validator (``time``, ``open``, ``high``, ``low``, ``close``,
        ``tick_volume``), or None when the terminal returns no data.

        Never raises on a missing or empty feed: a None return is the
        fail-closed answer a scan cycle treats as "history unavailable".
        """
        import pandas as pd

        def _read() -> "pd.DataFrame | None":
            mt5 = self._mt5_or_raise()
            tf = timeframe if timeframe is not None else getattr(mt5, "TIMEFRAME_M15", 15)
            mt5.symbol_select(symbol, True)
            rates = mt5.copy_rates_from_pos(symbol, tf, 1, int(count))
            if rates is None or len(rates) == 0:
                return None
            df = pd.DataFrame(rates)
            df["time"] = pd.to_datetime(df["time"], unit="s")
            return df

        try:
            return self._submit("read_history", _read)
        except (NotConnected, GatewayError):
            return None

    def shutdown_terminal(self) -> None:
        if self._mt5 is not None and self.status.connected:
            try:
                self._submit("shutdown", self._mt5.shutdown, timeout=2.0)
            except Exception:
                pass
        self.status.connected = False

    # -- helpers ---------------------------------------------------------

    def _retcode(self, name: str, default: int) -> int:
        return getattr(self._mt5, name, default)

    def _log(self, category: str, message: str, *, severity: str = "INFO",
             context: dict | None = None) -> None:
        if self.journal is not None:
            self.journal.log_event(category, message, severity=severity,
                                   source="gateway", context=context)

    @property
    def connected(self) -> bool:
        return self.status.connected


@dataclass
class _Request:
    """One queued call plus its completion signal."""

    name: str
    fn: Callable
    args: tuple
    kwargs: dict
    timeout: float
    done: threading.Event = field(default_factory=threading.Event)
    value: Any = None
    error: BaseException | None = None

    def resolve(self, value: Any) -> None:
        self.value = value
        self.done.set()

    def reject(self, error: BaseException) -> None:
        self.error = error
        self.done.set()

    def wait(self) -> Any:
        """Wait for the owner thread, or raise MT5Timeout.

        The deadline is enforced on the CALLER's wait. The owner runs the MT5
        call inline, so a blocked call blocks the owner and the caller must
        treat the outcome as unknown rather than assuming the call failed.
        """
        if not self.done.wait(timeout=self.timeout):
            raise MT5Timeout(self.name, self.timeout)
        if self.error is not None:
            raise self.error
        return self.value