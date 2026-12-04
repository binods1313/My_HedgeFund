"""Preflight ritual (ported from Vector's ee51938 pattern).

Two guards, both advisory-loud and never silently bypassed:

  1. ``verify_account_identity`` — hard-anchor the attached terminal's account
     to the configured login/server. On mismatch returns False with a reason;
     the engine must pause execution and log CRITICAL. This is the same
     fingerprint check the account guard already runs; this function makes it
     explicit and callable at attach and per cycle.
  2. ``network_preflight`` — probe the providers the engine depends on
     (DeepSeek/Apinex/Telegram) and journal reachability. Fail-open: a network
     blip is logged, never fatal.

Both write ``preflight_account`` / ``preflight_network`` journal events when a
journal is supplied.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

from engine.account_guard import Fingerprint, fingerprint_from_account

logger = logging.getLogger(__name__)

#: Providers probed by network_preflight, in order.
PREFLIGHT_PROVIDERS = ("deepseek", "apinex", "telegram")


def verify_account_identity(
    broker: Any,
    expected_login: int | str | None,
    expected_server: str | None,
    journal: Any = None,
    *,
    phase: str = "preflight",
    account: Any = None,
) -> tuple[bool, str]:
    """Compare the attached terminal's account to the expected anchor.

    Returns ``(ok, reason)``. A mismatch is never a soft warning: the caller
    must pause execution (the account guard already does this on session
    refresh) and the reason is written as a CRITICAL journal event.

    ``account`` may be a pre-fetched ``account_info()`` result to avoid a
    second read when the caller already has one; otherwise it is read here.
    """
    expected = Fingerprint(login=int(expected_login) if expected_login is not None else None,
                          server=expected_server)
    if account is None:
        try:
            account = broker.account_info()
        except Exception as exc:  # noqa: BLE001
            ok, reason = False, f"account_info failed: {type(exc).__name__}: {exc}"
            _log(journal, "preflight_account", reason, severity="CRITICAL",
                 phase=phase)
            return ok, reason

    found = fingerprint_from_account(account)
    if expected.is_empty():
        ok, reason = True, "no configured account anchor; preflight skipped"
        _log(journal, "preflight_account", reason, severity="INFO", phase=phase)
        return ok, reason

    if found.is_empty():
        # Terminal connected but account unreadable: this is the degraded
        # "accountless" state, not a wrong account. Existing recovery handles
        # it (heartbeat continues, trading stays blocked); the hard-anchor
        # must not force a shutdown here or it breaks that recovery.
        ok, reason = True, "account unreadable; identity not verifiable (kept blocked by account guard)"
        _log(journal, "preflight_account", reason, severity="WARNING", phase=phase)
        return ok, reason

    if found.matches_configured(expected):
        ok, reason = True, (
            f"account identity OK: {_mask_login(found.login)}@{found.server}")
        _log(journal, "preflight_account", reason, severity="INFO", phase=phase)
        return ok, reason

    reason = (
        f"Account mismatch: expected {_mask_login(expected.login)}@{expected.server}, "
        f"found {_mask_login(found.login)}@{found.server}")
    _log(journal, "preflight_account", reason, severity="CRITICAL", phase=phase)
    return False, reason


def network_preflight(
    health_checks: dict[str, Callable[[], tuple[bool, str]]],
    journal: Any = None,
    *,
    phase: str = "preflight",
) -> dict[str, bool]:
    """Probe provider reachability and journal the result.

    ``health_checks`` maps provider name -> callable returning (ok, detail).
    Fail-open: a failed probe is recorded but never raises.
    """
    results: dict[str, bool] = {}
    for name, check in health_checks.items():
        try:
            ok, detail = check()
        except Exception as exc:  # noqa: BLE001 - a probe failure is not fatal
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        results[name] = ok
        severity = "INFO" if ok else "WARNING"
        _log(journal, "preflight_network", f"{name}: {detail}",
             severity=severity, phase=phase)
    return results


def _mask_login(login) -> str:
    text = str(login or "?")
    if len(text) <= 3:
        return "*" * len(text)
    return "*" * (len(text) - 3) + text[-3:]


def _log(journal, kind: str, message: str, *, severity: str, phase: str):
    if journal is None or not hasattr(journal, "log_event"):
        return
    try:
        journal.log_event(kind, message, severity=severity, source="preflight",
                          context={"kind": kind, "phase": phase})
    except Exception:  # noqa: BLE001 - audit must never break a run
        pass
