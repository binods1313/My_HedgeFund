# Stage 9 — Evidence-Companion Executive Summary

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** summary of the frequency/near-miss/opportunity analyses.

## Document tree

1. `docs/stage9_signal_frequency_review.md` — frequency + suppression basics
2. `docs/stage9_trade_rate_projection.md` — expected candidates/approvals per day/week
3. `docs/stage9_near_miss_analysis.md` — most common missing components
4. `docs/stage9_confluence_statistics.md` — per-component trigger/agreement (pending probe)
5. `docs/stage9_live_symbol_distribution.md` — per-symbol opportunity ranking
6. `docs/stage9_timeline_forecast.md` — calendar time to 50/100/200 trades
7. `docs/stage9_candidate_monitor.md` — automated near-miss monitor (tool)
8. `docs/stage9_big_question.md` — quiet market vs selective strategy

## Candidate frequency assessment
- 125 evaluations / 47 scan cycles / **1 candidate** (EURUSD SELL, 13:15).
- Candidate probability ≈0.008/eval; **expected ≈12 cand/day (range 2–68)**.
- **One candidate every few hours is expected**, not abnormal, under the frozen
  full-confluence strategy.

## Timeline projection
- 50 / 100 / 200 trades: expected ≈5 / 10 / 19 days (best ≈1/2/4; slow
  ≈23/46/91). (Full table in doc 6.)

## Near-miss & bottleneck
- 44 near-misses (≥3/5); **fibonacci OTE** is the top failed component (41/52).
- ema ribbon second (8); vwap third (3).

## Recommendation
**Keep validation running under the frozen strategy.** No confluence, threshold,
confidence, filter, weight, or risk changes. Use the candidate monitor for
evidence; expect low candidate frequency by design.

_Summary only. No strategy changes._
