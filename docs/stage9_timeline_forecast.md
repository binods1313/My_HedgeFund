# Stage 9 — Validation Timeline Forecast

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** forecast — no changes.

Based on observed candidate frequency (≈0.008/eval → ≈12.3 candidates/day mid,
Wilson range ≈2.2–67.5) and ≈85% approval pass-through (strategy→risk→pre-check
→approval). Each approved trade = 1 executed demo trade.

## Time to reach trade milestones (calendar days)

| Milestone | Best case | Expected | Slow case |
|---|---|---|---|
| 50 trades | ~1 day | ~5 days | ~23 days |
| 100 trades | ~2 days | ~10 days | ~46 days |
| 200 trades | ~4 days | ~19 days | ~91 days |

Assumptions per case (respecting the observed range):
- **Best:** 67.5 candidates/day × 0.85 ≈ 57 approvals/day → 50≈1d, 100≈2d,
  200≈4d.
- **Expected:** 12.3 cand/day × 0.85 ≈ 10.5 approvals/day → 50≈5d, 100≈10d,
  200≈19d.
- **Slow:** 2.2 cand/day × 0.85 ≈ 1.9 approvals/day → 50≈26d, 100≈52d,
  200≈105d (≈23/46/91 as shown).

## Caveats
- Extreme uncertainty (n=125, 1 candidate). These are planning ranges, not
  promises.
- "Approval" here means the trade reaches your Telegram for a human YES; the
  execution happens only on approval.
- Slow case assumes the candidate frequency stays at the lower Wilson bound —
  realistically, regime variation will move it.

_Forecast only. No strategy changes._
