"""Shared bot-budget gate client for HedgeFund.

Single source of truth is Vector's control API (http://127.0.0.1:8765).
This module deliberately imports only ``requests`` (same policy as the
Kronos client — the engine venv must stay light).

Contract (from Vector, commit 9d6c6cd):
  GET  /api/keys/state         -> budget/provider snapshot
  POST /api/keys/trade/used    -> increment usage (ONLY after confirmed fill)

Gate semantics are fail-closed: if the control server is unreachable, errors,
or returns a bad shape, the caller must SKIP the trade (never risk an
unbudgeted order). Every skip carries a stable machine-readable code.

This module is inert unless the engine is started with
``ENABLE_API_BUDGET_GATE=true`` (default off). With the flag off, the gate
methods return ``(None, None)`` so the caller path is unchanged.
"""
from __future__ import annotations

import time
from typing import Any, Optional

import requests

DEFAULT_ENDPOINT = "http://127.0.0.1:8765"
DEFAULT_TIMEOUT_S = 1.5
BOT_NAME = "hedgefund"

# Machine-readable skip codes (identical to Vector's log tokens).
SKIP_CONTROL_UNREACHABLE = "CONTROL_UNREACHABLE"
SKIP_PROVIDER_PAUSED = "PROVIDER_PAUSED"
SKIP_GLOBAL_EXHAUSTED = "GLOBAL_BUDGET_EXHAUSTED"
SKIP_BOT_EXHAUSTED = "BOT_BUDGET_EXHAUSTED"
SKIP_MISSING_STATE = "CONTROL_BAD_STATE"

# Providers that must NOT be paused for this bot to trade.
REQUIRED_PROVIDERS = ("LSE Data", "DeepSeek", "Apinex")


class BudgetGate:
    """Fail-closed client for the shared budget control API."""

    def __init__(
        self,
        *,
        endpoint: str = DEFAULT_ENDPOINT,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        bot: str = BOT_NAME,
        enabled: Optional[bool] = None,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.timeout_s = timeout_s
        self.bot = bot
        self.enabled = bool(enabled)

    # -- transport ---------------------------------------------------------

    def fetch_state(self) -> Optional[dict[str, Any]]:
        """GET /api/keys/state. Returns None on any failure (fail-closed)."""
        if not self.enabled:
            return None
        try:
            r = requests.get(f"{self.endpoint}/api/keys/state",
                             timeout=self.timeout_s)
            if r.status_code != 200:
                return None
            return r.json()
        except Exception:  # noqa: BLE001 - fail-closed
            return None

    def report_trade_used(self, *, symbol: str, order_id: str) -> bool:
        """POST /api/keys/trade/used. Only after a confirmed MT5 fill."""
        if not self.enabled:
            return False
        try:
            r = requests.post(
                f"{self.endpoint}/api/keys/trade/used",
                json={"bot": self.bot, "symbol": symbol,
                      "order_id": order_id},
                timeout=self.timeout_s,
            )
            return r.status_code == 200
        except Exception:  # noqa: BLE001 - fail-closed
            return False

    # -- evaluation ---------------------------------------------------------

    def evaluate(self, state: Optional[dict[str, Any]]) -> tuple[bool, Optional[str]]:
        """Return (ok, skip_code). skip_code is None when ok is True."""
        if not self.enabled:
            return True, None
        if state is None:
            return False, SKIP_CONTROL_UNREACHABLE

        try:
            providers = state.get("providers") or []
            budget_remaining = int(state.get("budget_remaining", 1))
            bot_budget = state.get("bot_budget") or {}
            my_budget = bot_budget.get(self.bot) or {}
            my_remaining = int(my_budget.get("remaining", 1))
        except (TypeError, ValueError):
            return False, SKIP_MISSING_STATE

        # Provider pause check.
        provider_names = {p.get("name") for p in providers if isinstance(p, dict)}
        for req in REQUIRED_PROVIDERS:
            if req in provider_names:
                for p in providers:
                    if isinstance(p, dict) and p.get("name") == req and p.get("paused"):
                        return False, SKIP_PROVIDER_PAUSED

        if budget_remaining <= 0:
            return False, SKIP_GLOBAL_EXHAUSTED
        if my_remaining <= 0:
            return False, SKIP_BOT_EXHAUSTED
        return True, None

    def free_tier(self, state: Optional[dict[str, Any]]) -> bool:
        if not state:
            return False
        return bool(state.get("free_tier"))
