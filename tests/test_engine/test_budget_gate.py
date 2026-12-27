"""Tests for the shared budget gate (Vector control API contract).

Covers: enabled-by-flag, fail-closed on unreachable, provider pause,
global and per-bot exhaustion, and increment-on-confirmed-fill.
"""
from __future__ import annotations

import pytest

from engine.budget_gate import (
    BudgetGate,
    SKIP_BOT_EXHAUSTED,
    SKIP_CONTROL_UNREACHABLE,
    SKIP_GLOBAL_EXHAUSTED,
    SKIP_MISSING_STATE,
    SKIP_PROVIDER_PAUSED,
)
from engine import budget_gate as _bg


def _state(*, budget_remaining=15, bot_remaining=6, free_tier=True,
           providers=None):
    return {
        "trade_budget_cap": 15,
        "trades_used_today": 0,
        "trades_used_per_bot": {"vector": 0, "hedgefund": 0},
        "budget_remaining": budget_remaining,
        "free_tier": free_tier,
        "bot_budget": {
            "vector": {"allocation_pct": 60, "cap": 9,
                       "used_today": 0, "remaining": 9},
            "hedgefund": {"allocation_pct": 40, "cap": 6,
                          "used_today": 0, "remaining": bot_remaining},
        },
        "providers": providers or [],
    }


def _gate(**kw):
    kw.setdefault("enabled", True)
    return BudgetGate(**kw)


class TestEvaluate:
    def test_ok_when_budget_available(self):
        g = _gate()
        ok, code = g.evaluate(_state())
        assert ok is True
        assert code is None

    def test_disabled_gate_always_passes(self):
        g = BudgetGate(enabled=False)
        assert g.evaluate(None) == (True, None)
        assert g.evaluate({}) == (True, None)

    def test_fail_closed_on_none_state(self):
        g = _gate()
        ok, code = g.evaluate(None)
        assert ok is False
        assert code == SKIP_CONTROL_UNREACHABLE

    def test_fail_closed_on_bad_shape(self):
        g = _gate()
        ok, code = g.evaluate({"budget_remaining": "not-an-int"})
        assert ok is False
        assert code == SKIP_MISSING_STATE

    def test_provider_paused_blocks(self):
        g = _gate()
        state = _state(providers=[
            {"name": "LSE Data", "paused": False},
            {"name": "DeepSeek", "paused": True},
            {"name": "Apinex", "paused": False},
        ])
        ok, code = g.evaluate(state)
        assert ok is False
        assert code == SKIP_PROVIDER_PAUSED

    def test_provider_not_paused_passes(self):
        g = _gate()
        state = _state(providers=[
            {"name": "LSE Data", "paused": False},
            {"name": "DeepSeek", "paused": False},
            {"name": "Apinex", "paused": False},
        ])
        assert g.evaluate(state) == (True, None)

    def test_global_budget_exhausted(self):
        g = _gate()
        assert g.evaluate(_state(budget_remaining=0)) == \
            (False, SKIP_GLOBAL_EXHAUSTED)

    def test_bot_budget_exhausted(self):
        g = _gate()
        assert g.evaluate(_state(bot_remaining=0)) == \
            (False, SKIP_BOT_EXHAUSTED)

    def test_free_tier_flag(self):
        g = _gate()
        assert g.free_tier(_state(free_tier=True)) is True
        assert g.free_tier(_state(free_tier=False)) is False
        assert g.free_tier(None) is False


class TestTransport:
    def test_fetch_state_unreachable_returns_none(self, monkeypatch):
        def _boom(*a, **k):
            raise ConnectionError("refused")
        monkeypatch.setattr(_bg.requests, "get", _boom)
        g = _gate()
        assert g.fetch_state() is None

    def test_fetch_state_non200_returns_none(self, monkeypatch):
        class R:
            status_code = 503
            def json(self):
                return {}
        monkeypatch.setattr(_bg.requests, "get", lambda *a, **k: R())
        g = _gate()
        assert g.fetch_state() is None

    def test_fetch_state_ok(self, monkeypatch):
        class R:
            status_code = 200
            def json(self):
                return _state()
        monkeypatch.setattr(_bg.requests, "get", lambda *a, **k: R())
        g = _gate()
        st = g.fetch_state()
        assert st is not None
        assert st["budget_remaining"] == 15

    def test_report_trade_used_sends_bot_and_order(self, monkeypatch):
        captured = {}

        class R:
            status_code = 200
        def _post(url, json, timeout):
            captured["json"] = json
            return R()
        monkeypatch.setattr(_bg.requests, "post", _post)
        g = _gate()
        assert g.report_trade_used(symbol="EURUSD", order_id="123456") is True
        assert captured["json"] == {
            "bot": "hedgefund", "symbol": "EURUSD", "order_id": "123456"}

    def test_report_trade_used_failure(self, monkeypatch):
        def _boom(*a, **k):
            raise ConnectionError("refused")
        monkeypatch.setattr(_bg.requests, "post", _boom)
        g = _gate()
        assert g.report_trade_used(symbol="EURUSD", order_id="1") is False

    def test_report_disabled_returns_false(self):
        g = BudgetGate(enabled=False)
        assert g.report_trade_used(symbol="EURUSD", order_id="1") is False
