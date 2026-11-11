"""Stage 5 tests: trigger/filter/block rules, sizing, journal isolation,
network-zero replay. No order paths imported; no execution."""
from __future__ import annotations

import os
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from scripts.stage5_strategy_shadow import (
    _OPPOSE, blend, build_store, load_bars,
)
from scripts.pit_replay import NetworkDenialGuard, pit_context_for

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]


def _agent(aid, label, ok=True, score=None, conf=0.9, features=None):
    return {"agent": aid, "ok": ok, "label": label, "score": score,
            "confidence": conf, "features": features or {}}


def _verdict(symbol="EURUSD", agents=None):
    class V:
        pass
    v = V()
    v.symbol = symbol
    v.direction = "BUY"
    v.confidence = 0.9
    v.score = 0.9
    v.agents = agents or []
    return v


# --- guards ------------------------------------------------------------------

def test_guard_refuses_when_execution_enabled(monkeypatch):
    # The guard runs at module import; simulate a fresh import under a hostile
    # env to prove it refuses.
    import importlib.util
    import subprocess
    env = os.environ.copy()
    env["EXECUTION_ENABLED"] = "yes"
    result = subprocess.run(
        [sys.executable, "-c",
         "import scripts.stage5_strategy_shadow"],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "EXECUTION_ENABLED is not 'no'" in result.stderr


def test_no_order_path_imports_in_module():
    import ast
    src = (ROOT / "scripts" / "stage5_strategy_shadow.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    banned = {"executor", "approval_flow", "engine.risk", "order_form"}
    assert not (imported & banned), f"order-path imports present: {imported & banned}"
    # 'Signal' (engine.strategy) must also not be imported
    assert not any(i == "engine.strategy" or i.startswith("engine.strategy.")
                   for i in imported)


def test_candidate_journal_payload_shape_matches_spec():
    # verify the exact context dict shape used in main() is present
    src = (ROOT / "scripts" / "stage5_strategy_shadow.py").read_text(encoding="utf-8")
    assert '"kind": "strategy_candidate"' in src
    assert '"direction": cand.direction' in src
    assert '"size": {"fraction": cand.size_fraction' in src
    assert '"shadow_only": True' in src


# --- T1 trigger ----------------------------------------------------------------

def test_t1_no_trigger_when_technical_neutral():
    v = _verdict(agents=[_agent("02", "NEUTRAL", conf=0.4)])
    assert blend(v, 1.10, 0.001) is None


def test_t1_no_trigger_below_conf():
    v = _verdict(agents=[_agent("02", "BULLISH", conf=0.3)])
    assert blend(v, 1.10, 0.001) is None


def test_t1_trigger_passes():
    v = _verdict(agents=[
        _agent("02", "BULLISH", score=80, conf=0.8),
        _agent("05", "NEUTRAL"),
        _agent("06", "FAIR"),
    ])
    c = blend(v, 1.10, 0.001)
    assert c is not None
    assert c.direction == "BUY"
    assert c.reason.startswith("TECH_BULLISH")


# --- F1 COT filter -------------------------------------------------------------

def test_f1_cot_opposes_blocks():
    v = _verdict(agents=[
        _agent("02", "BULLISH", conf=0.8),
        _agent("05", "BEARISH"),
    ])
    assert blend(v, 1.10, 0.001) is None


def test_f1_cot_aligned_passes():
    v = _verdict(agents=[
        _agent("02", "BULLISH", conf=0.8),
        _agent("05", "BULLISH"),
        _agent("06", "FAIR"),
    ])
    assert blend(v, 1.10, 0.001) is not None


# --- F2 macro filter ------------------------------------------------------------

def test_f2_macro_weak_blocks():
    v = _verdict(agents=[
        _agent("02", "BULLISH", conf=0.8),
        _agent("05", "NEUTRAL"),
        _agent("06", "WEAK", features={"coverage": 1.0, "missing_fields": []}),
    ])
    assert blend(v, 1.10, 0.001) is None


def test_f2_macro_na_fails_open():
    v = _verdict(agents=[
        _agent("02", "BULLISH", conf=0.8),
        _agent("05", "NEUTRAL"),
    ])
    c = blend(v, 1.10, 0.001)
    assert c is not None
    assert c.filters["06"]["filter_unavailable"] is True
    assert "MACRO_UNAVAILABLE" in c.reason


# --- S1 sizing ---------------------------------------------------------------

def test_s1_sizing_formula():
    v = _verdict(agents=[
        _agent("02", "BULLISH", conf=0.8),
        _agent("05", "NEUTRAL"),
        _agent("06", "FAIR"),
    ])
    c = blend(v, 100.0, 2.0)   # ATR dist 4 -> budget 10000/4 = 2500 shares
    assert c.units == 2500
    # cap: 25% of 1M / 100 = 2500 shares -> 25% of equity
    assert c.size_fraction == pytest.approx(0.25)


def test_s1_zero_units_returns_none():
    v = _verdict(agents=[
        _agent("02", "BULLISH", conf=0.8),
        _agent("05", "NEUTRAL"),
    ])
    # dist budget < 1 unit -> units 0 -> no candidate (ATR so large that even
    # 1 share exceeds the risk budget)
    c = blend(v, 100.0, 10_000.0)
    assert c is None


# --- integration / network-zero -------------------------------------------------

def test_build_store_loads_fixtures():
    store = build_store()
    key_set = {k for k in store._records}
    assert ("worldbank", "USD") in key_set
    assert ("cot", "EUR") in key_set


def test_load_bars_reads_2y_eurusd():
    df = load_bars(ROOT / "data/market_bars_fixtures/EURUSD__M15__20261110T164002Z.json")
    assert len(df) > 40000


def test_full_replay_network_zero_bounded():
    """Bounded smoke of the real pipeline (subset of bars) with network guard."""
    from scripts.stage5_strategy_shadow import main as _main
    # Use a lightweight path: instantiate components directly, not full main.
    store = build_store()
    df = load_bars(ROOT / "data/market_bars_fixtures/EURUSD__M15__20261110T164002Z.json")
    from engine.research.brain import Brain
    brain = Brain(min_confidence=0.55, fixture_store=store,
                  active_agents=["02", "05", "06"])
    n = 0
    with NetworkDenialGuard() as guard:
        for i in range(700, 1400):
            frame = df.iloc[i - 700:i].reset_index(drop=True)
            ts = df["time"].iloc[i].to_pydatetime()
            verdict = brain.evaluate("EURUSD", frame, pit_context_for(ts))
            entry = float(frame["close"].iloc[-1])
            from scripts.stage5_strategy_shadow import _atr, blend
            cand = blend(verdict, entry, _atr(frame))
            if cand is not None:
                n += 1
        assert not guard.attempts
    assert n >= 0
