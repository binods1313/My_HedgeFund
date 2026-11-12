# Stage 9 — Confluence Component Statistics

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** evidence — no changes.

Probe: `scripts/confluence_probe.py` ran the **frozen** strategy on recent MT5
M15 history (up to 600 bars/symbol, every 3rd bar, 16 symbols) → **1504
evaluations**. Read-only; no writes/orders.

## Per-component trigger & agreement

| Component | Agreement rate | Failures (all evals) | Role |
|---|---|---|---|
| liquidity sweep | **97.3%** (1464/1504) | 40 | almost always present/agreeing |
| fair value gap | 68.7% (1033/1504) | 471 | frequently agrees |
| vwap | 38.9% (585/1504) | 919 | often agrees |
| ema ribbon | 19.1% (288/1504) | 1216 | usually opposes |
| **fibonacci OTE** | **4.0%** (60/1504) | **1444** | **almost always the blocker** |

Trigger note: the strategy is directional per setup; the trigger counts are
not independent per block, but agreement is the meaningful figure here.

## Agreement distribution (of 5 blocks)

| Agree | Count | % |
|---|---|---|
| 0 | 26 | 1.7 |
| 1 | 377 | 25.1 |
| 2 | 531 | 35.3 |
| 3 | 301 | 20.0 |
| 4 | 257 | 17.1 |
| 5 | 12 | 0.8 |

- Candidate rate (5/5): 12/1504 = **0.80%**
- Near-miss rate (≥3/5): 570/1504 = **37.9%**

## Near-miss failed component (≥3/5)

| Failed component | Count |
|---|---|
| fibonacci OTE | 523 |
| ema ribbon | 282 |
| vwap | 49 |
| fair value gap | 5 |

## Co-occurrence
- When 4/5 blocks agree, the missing block is **fibonacci OTE** in the large
  majority of cases (and ema ribbon second). OTE and ema ribbon both failing is
  the most common 3/5 pattern.

## Bottleneck
**fibonacci OTE is the bottleneck.** It agrees only 4.0% of the time and is the
single largest contributor to near-miss failures (523) and total failures
(1444). The strategy's strict "all required blocks must agree" rule turns this
one low-frequency component into the effective candidate gate.

## Scope
Observation only. **No change is recommended** — the strategy is frozen by
design; this documents why candidate frequency is low.

_Evidence only. No strategy changes._
