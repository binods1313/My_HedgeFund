"""Stage 5 — execution strategy shadow (Option B).

Blends Stage-4 modules into candidate trade vectors (Asset, Direction, Size,
Reason) and journals them under `strategy_candidate` — journal only, never an
order path.

Rules (approved in docs/stage5_strategy_logic_plan.md):
  T1  Module 02 must be directional with confidence >= 0.5 (no trigger => no
      candidate).
  F1  Module 05 (COT) binary block: if it opposes the trigger, block.
  F2  Module 06 (macro) WEAK block; N/A => fail-open (no block, but record
      filter_unavailable).
  S1  Fixed-fraction sizing: risk 1% of shadow equity on an ATR-based stop,
      capped by max position fraction (reuses Tier-1 sizing semantics).

Safety:
  - `EXECUTION_ENABLED` must be "no" at import and runtime; else import fails.
  - NetworkDenialGuard wraps the whole run; any network attempt fails it.
  - No imports from executor/approval/risk order paths.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from engine.research.brain import Brain
from engine.research.fixtures import FixtureRecord, FixtureStore, record_from_dict
from scripts.pit_replay import NetworkDenialGuard, pit_context_for

ROOT = Path(__file__).resolve().parent.parent

# --- safety guard ----------------------------------------------------------
if os.environ.get("EXECUTION_ENABLED", "no").strip().lower() != "no":
    raise RuntimeError(
        "stage5 shadow refuses to run: EXECUTION_ENABLED is not 'no'")

# --- config -----------------------------------------------------------------
LEGACY_AGENTS = ("02", "05", "06")
WINDOW = 700
RISK_FRACTION = 0.01
MAX_POSITION_FRACTION = 0.25
ATR_K = 2.0
MIN_TRIGGER_CONF = 0.5
SHADOW_EQUITY = 1_000_000.0  # canonical shadow account basis
ENGINE_JOURNAL = ROOT / "data" / "engine_5057151780.db"
BARS = {
    "EURUSD": "data/market_bars_fixtures/EURUSD__M15__20261110T164002Z.json",
    "GBPUSD": "data/market_bars_fixtures/GBPUSD__M15__20261110T164004Z.json",
    "AUDUSD": "data/market_bars_fixtures/AUDUSD__M15__20261110T163946Z.json",
    "USDJPY": "data/market_bars_fixtures/USDJPY__M15__20261110T164013Z.json",
    "XAUUSD": "data/market_bars_fixtures/XAUUSD__M15__20261110T164006Z.json",
}
FIXTURE_DIRS = [
    ROOT / "data" / "fund_fixtures",
    ROOT / "data" / "pilot_fixtures",
    ROOT / "data" / "pilot_fixtures_multicurr",
]

_OPPOSE = {
    ("BUY", "BEARISH"),
    ("SELL", "BULLISH"),
}
_DIR_FROM_LABEL = {
    "BULLISH": "BUY",
    "BULLISH_ALIGNMENT": "BUY",
    "EDGE_BULLISH": "BUY",
    "BEARISH": "SELL",
    "BEARISH_ALIGNMENT": "SELL",
    "EDGE_BEARISH": "SELL",
}


@dataclass
class Candidate:
    symbol: str
    direction: str
    size_fraction: float
    units: int
    reason: str
    trigger: dict
    filters: dict
    ts_utc: str
    sizing: str = "shadow_non_broker"
    lots: float | None = None


def load_bars(path: Path) -> pd.DataFrame:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = raw.get("rows") if isinstance(raw, dict) else raw
    df = pd.DataFrame(rows)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    if "tick_volume" not in df.columns:
        df["tick_volume"] = 0
    return df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)


def build_store() -> FixtureStore:
    records: list[FixtureRecord] = []
    for d in FIXTURE_DIRS:
        for f in sorted(d.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            for item in data.get("records", []):
                rec = record_from_dict(item)
                records.append(rec)
                if rec.source == "worldbank" and rec.request != "USD":
                    from dataclasses import replace
                    records.append(replace(rec, id=rec.id + "__USD", request="USD"))
    return FixtureStore(records)


def _atr(df: pd.DataFrame) -> float:
    if len(df) < 2:
        return 0.0
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    prev = np.roll(close, 1)
    prev[0] = np.nan
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))
    return float(np.nanmean(tr[-14:])) if len(tr) >= 1 else 0.0


def _size(entry: float, atr: float) -> tuple[float, int]:
    """Fixed-fraction risk sizing -> (fraction, units)."""
    if not np.isfinite(entry) or entry <= 0 or not np.isfinite(atr) or atr <= 0:
        return RISK_FRACTION, 0
    dist = max(ATR_K * atr, 1e-9)
    budget = SHADOW_EQUITY * RISK_FRACTION
    units = int(np.floor(budget / dist))
    cap = int(np.floor(MAX_POSITION_FRACTION * SHADOW_EQUITY / entry))
    units = min(units, cap)
    fraction = (units * entry) / SHADOW_EQUITY if units else 0.0
    return round(fraction, 6), units


def blend(verdict, entry: float, atr: float, *, risk_engine=None,
          equity: float | None = None) -> Candidate | None:
    """Apply T1/F1/F2/S1 to a brain verdict; None when blocked."""
    agents = {a.get("agent"): a for a in (verdict.agents or [])}
    t = agents.get("02")
    if t is None or not t.get("ok"):
        return None
    trigger_label = t.get("label")
    direction = _DIR_FROM_LABEL.get(trigger_label)
    conf = float(t.get("confidence") or 0.0)
    if direction is None or conf < MIN_TRIGGER_CONF:
        return None  # T1

    filters = {}
    reasons = [f"TECH_{trigger_label}+conf{conf:.2f}"]

    cot = agents.get("05")
    if cot is not None and cot.get("ok"):
        cot_label = cot.get("label")
        blocked = (direction, cot_label) in _OPPOSE
        filters["05"] = {"label": cot_label, "blocked": blocked}
        if blocked:
            return None  # F1
        reasons.append(f"COT_{cot_label}")

    macro = agents.get("06")
    if macro is not None and macro.get("ok"):
        macro_label = macro.get("label")
        # F2: WEAK macro blocks the candidate regardless of direction (a weak
        # macro regime supports no directional edge); N/A fails open.
        macro_blocked = macro_label == "WEAK"
        filters["06"] = {
            "label": macro_label,
            "coverage": (macro.get("features") or {}).get("coverage"),
            "missing_fields": (macro.get("features") or {}).get("missing_fields"),
            "blocked": macro_blocked,
            "filter_unavailable": macro_label == "N/A",
        }
        if macro_blocked:
            return None  # F2
        reasons.append(f"MACRO_{macro_label}")
    else:
        filters["06"] = {"label": None, "blocked": False, "filter_unavailable": True}
        reasons.append("MACRO_UNAVAILABLE")

    symbol = verdict.symbol if hasattr(verdict, "symbol") else "?"
    spec = risk_engine._spec_for(symbol) if risk_engine is not None else None
    required = ("trade_tick_value", "trade_tick_size", "trade_contract_size",
                "volume_min", "volume_max", "volume_step")
    if spec is not None and all(spec.get(key) is not None for key in required):
        from engine.sizing import LotSizer
        from ui.risk_calc import SymbolSpec

        values = {key: float(spec[key]) for key in required}
        if (not all(np.isfinite(value) and value > 0 for value in values.values())
                or values["volume_max"] < values["volume_min"]
                or equity is None or not np.isfinite(equity) or equity <= 0
                or not np.isfinite(entry) or entry <= 0
                or not np.isfinite(atr) or atr <= 0):
            raise ValueError(f"{symbol}: invalid broker sizing inputs")
        broker_spec = SymbolSpec(
            symbol=symbol, category="", digits=0, point=values["trade_tick_size"],
            tick_size=values["trade_tick_size"],
            tick_value_loss=values["trade_tick_value"],
            contract_size=values["trade_contract_size"],
            volume_min=values["volume_min"], volume_max=values["volume_max"],
            volume_step=values["volume_step"])
        distance = ATR_K * atr
        risk_per_lot = distance / broker_spec.tick_size * broker_spec.tick_value_loss
        cap_lots = MAX_POSITION_FRACTION * equity / (entry * broker_spec.contract_size)
        budget = min(equity * RISK_FRACTION, cap_lots * risk_per_lot)
        result = LotSizer(broker_spec).size(entry, entry - distance, risk_budget=budget)
        if not result.ok:
            return None
        lots = result.lots
        units = int(lots * broker_spec.contract_size)
        fraction = round(lots * broker_spec.contract_size * entry / equity, 6)
        sizing = "broker"
    else:
        fraction, units = _size(entry, atr)
        lots = None
        sizing = "shadow_non_broker"
    if units <= 0:
        return None

    return Candidate(
        symbol=symbol,
        direction=direction,
        size_fraction=fraction,
        units=units,
        reason="|".join(reasons),
        trigger={"agent": "02", "label": trigger_label, "score": t.get("score"),
                 "confidence": conf},
        filters=filters,
        ts_utc="",
        sizing=sizing,
        lots=lots,
    )


def main(*, risk_engine=None, equity: float | None = None) -> int:
    store = build_store()
    candidates = 0
    from engine.journal import Journal
    journal = Journal(ENGINE_JOURNAL)
    try:
        for symbol, bars_path in BARS.items():
            df = load_bars(ROOT / bars_path)
            brain = Brain(min_confidence=0.55, fixture_store=store,
                          active_agents=list(LEGACY_AGENTS))
            with NetworkDenialGuard() as guard:
                for i in range(WINDOW, len(df)):
                    frame = df.iloc[i - WINDOW:i].reset_index(drop=True)
                    ts = df["time"].iloc[i].to_pydatetime()
                    verdict = brain.evaluate(symbol, frame, pit_context_for(ts))
                    entry = float(frame["close"].iloc[-1])
                    atr = _atr(frame)
                    cand = blend(verdict, entry, atr, risk_engine=risk_engine,
                                 equity=equity)
                    if cand is None:
                        continue
                    cand.ts_utc = ts.isoformat()
                    cand.symbol = symbol
                    journal.log_event(
                        "strategy_candidate",
                        f"{symbol}: {cand.direction} @ {cand.units}u "
                        f"({cand.size_fraction:.4%}) — {cand.reason}",
                        severity="INFO", source="engine",
                        context={
                            "kind": "strategy_candidate",
                            "symbol": cand.symbol,
                            "direction": cand.direction,
                            "size": {"fraction": cand.size_fraction,
                                     "units": cand.units,
                                     "basis": "risk_fixed_fraction",
                                     "sizing": cand.sizing, "lots": cand.lots},
                            "reason": cand.reason,
                            "trigger": cand.trigger,
                            "filters": cand.filters,
                            "ts_utc": cand.ts_utc,
                            "shadow_only": True,
                        },
                    )
                    candidates += 1
            if guard.attempts:
                print(f"{symbol}: FATAL network attempts={len(guard.attempts)}")
                return 2
            print(f"{symbol}: scanned; candidates so far={candidates}", flush=True)
        print(f"TOTAL candidates journaled: {candidates}")
        return 0
    finally:
        journal.close()


if __name__ == "__main__":
    raise SystemExit(main())
