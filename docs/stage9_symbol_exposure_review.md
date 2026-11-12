# Stage 9 — Symbol Exposure Review

**Branch:** `stage9-demo-validation` · **Date:** 2026-11-12 · **Status:** review — no strategy changes, no code changes, evidence only.

Sources: Stage 4 multicurrency pilot (`data/stage4_multicurrency_pilot_metrics.json`), Stage 4 phase-C legacy metrics (`data/stage4_phaseC_metrics__*.json`), candidate-tier1 experiments (`data/candidate_experiment_tier1__*.json`), config `tradable_symbols`.

---

## 1. Candidate share (from Stage 4 pilot verdict counts)

The pilot scanned ~3,300 M15 stamps per symbol and produced a directional verdict
(BUY/SELL) on most. Candidate share below = that symbol's directional verdicts
÷ total directional verdicts across the four pilot symbols.

| Symbol | Scans | BUY | SELL | HOLD | Directional % | Avg confidence | **Candidate share %** |
|---|---|---|---|---|---|---|---|
| EURUSD | 3300 | 1054 | 1582 | 664 | 79.9% | 0.799 | **26.1%** |
| GBPUSD | 3300 | 1062 | 1235 | 1003 | 69.6% | 0.694 | **22.7%** |
| AUDUSD | 3291 | 1162 | 1318 | 811 | 75.4% | 0.780 | **24.5%** |
| USDJPY | 3291 | 1560 | 1138 | 593 | 82.0% | 0.813 | **26.7%** |
| XAUUSD | 3300 | 807 | 1480 | 1013 | 69.3% | 0.742 | (phase C legacy; not in pilot share) |

Candidate generation is well spread across the four FX majors; no single FX
symbol dominates (>27%). XAUUSD generates fewer directional candidates (69%
vs ~75–82% for FX) and carries a distinct profile (see §6).

---

## 2. Projected trade share

Under the demo policy (human approval, per-symbol cap 2, max 5 open, 0.5% per
trade), projected trade share tracks candidate share but is moderated by the
approval rate and the per-symbol cap:

- FX majors (EURUSD/GBPUSD/AUDUSD/USDJPY) would see roughly equal trade counts,
  bounded by the per-symbol cap of 2 and portfolio cap of 5. Projected trade
  share ≈ candidate share (each ~22–27%).
- XAUUSD projected trade share is **constrained** by the policy cap (1 open
  XAUUSD at a time) regardless of candidate volume → XAUUSD trade share will
  be materially below its candidate share and **below 20%**.

---

## 3. Projected risk share

Risk per trade = entry-to-stop risk (0.5% cap) × volume. With equal sizing,
projected risk share would mirror trade share. Because XAUUSD has a much larger
dollar-per-point value and volatile ATR, its per-position risk is policy-capped
at 0.5%, and the single-position cap keeps its aggregate risk share ≤ 1.5% of
equity. The FX majors then carry the bulk of aggregate risk (each ≤ 2–3% of
equity under the 5-open / 2-per-symbol caps).

---

## 4. Opportunity concentration

- Highest opportunity concentration: **USDJPY** (82% directional, highest avg
  confidence 0.813) and **EURUSD** (79.9%, 0.799). These are the two most
  active candidate generators.
- Moderate: AUDUSD (75.4%, 0.780), GBPUSD (69.6%, 0.694 — most split, lowest
  confidence).
- Lower candidate density: XAUUSD (69.3% directional, 0.742).

None of the four FX majors individually exceeds 27% of candidate share, so no
single-symbol opportunity dominance exists in the pilot. The concentration
concern is **XAUUSD's risk-per-position**, not its candidate count.

---

## 5. Historical dominance

- **EURUSD** is the most-studied symbol in the repo (agent03 validation 3300
  scans, brain-shadow replay files, candidate-tier1 experiments all EURUSD).
  Historical evidence is strongest here.
- CurrencyJPY, GBPUSD, AUDUSD have Stage 4 pilot evidence; XAUUSD has phase-C
  legacy metrics.
- **Forward-record caution:** all evidence to date is candidate generation /
  replay (gross price-R mechanics, idealized zero slippage). No live/demo
  execution history exists for any symbol. Nothing here predicts forward edge;
  it only informs exposure sizing.

---

## 6. XAUUSD special focus

XAUUSD characteristics from evidence + instrument profile:
- Candidate share relatively lower (69.3% directional), avg confidence 0.742.
- Large notional per volume unit (gold ~100 oz/lot; tick/tick-size magnitudes
  far exceed FX) → same lot size = much larger dollar risk.
- Typically wider spreads and higher volatility → wider stops, higher spread
  cost per trade, larger gap/slippage exposure.
- The candidate-tier1 experiments were FX-only; XAUUSD has **no** candidate
  replay evidence in this repo, only phase-C legacy metrics.

**Recommendation: XAUUSD requires TIGHTER CONTROLS — reduced position limit and
reduced risk allocation.** Specifically:
1. **Reduced position limit:** max **1 open XAUUSD position** at a time
   (vs 2 for FX).
2. **Reduced risk allocation:** per-trade risk cap for XAUUSD set to **0.25%
   of equity** (half the 0.5% FX cap).
3. **Tighter exposure cap:** total XAUUSD risk ≤ 1.5% of equity; XAUUSD
   excluded from the per-symbol trade-share projection (kept < 20% of trades).
4. XAUUSD orders must pass the same demo boundary / fingerprint / spread / stop
   geometry gates as all symbols.

Justification: the instrument's notional and volatility make a same-size
position strictly riskier than FX; the policy caps that risk without changing
any candidate or signal logic. This is a **risk-control decision**, not a
strategy change. The forward record will test whether the tighter cap is
adequate; it will not test a modified XAUUSD strategy.

---

## 7. Narrative conclusions

- The five required symbols are all tradable and all have evidence artifacts
  (four from the Stage 4 pilot, XAUUSD from phase-C legacy).
- Candidate generation is balanced across FX majors → no single FX symbol
  needs special controls beyond the standard caps.
- **XAUUSD is the one symbol that justifies differential controls** (reduced
  position limit, reduced risk allocation, tighter cap) purely on instrument
  risk grounds.
- All numbers above are candidate-generation artifacts; they must be treated as
  exposure-sizing inputs, **not** as performance evidence.

---

## Scope guard
No strategy changes. No code changes. This is a policy/review document only.
