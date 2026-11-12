# Stage 9 — Forward Trade Rate Projection

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** projection from observed data — no strategy changes.

## Observed basis (session 2026-11-12, 12:35–15:12 UTC)

| Measure | Observed |
|---|---|
| Scan cycles (IDLE → SCANNING) | 47 |
| M15 closed-bar evaluations | 125 |
| Candidates (5/5 confluence) | 1 |
| Candidate probability per evaluation | 0.0080 (1/125) |
| Approximation | 2.6 h | 

## Estimates under the frozen strategy

| Estimate | Mid | 95% range (Wilson) |
|---|---|---|
| Evaluations per day (96 bars × 16 symbols) | 1536 | — |
| Candidates per day | ≈12.3 | 2.2 – 67.5 |
| Candidates per week | ≈86 | 15 – 472 |
| Approvals per week (≈85% of candidates past risk/pre-check) | ≈73 | 13 – 401 |

Assumptions:
- 16-symbol universe, M15, ~24h scanning (forex session hours apply).
- Strategy frozen; candidate probability per evaluation stays ≈0.008.
- ~85% of full-confluence candidates pass the risk pre-check (spread/geometry/
  caps) — the single observed candidate passed risk (`order approved`) and was
  only cap-blocked pre-fix; the cap is now raised.

Confidence note: the candidate probability rests on **n=125, one success**; the
Wilson interval is wide. These are planning estimates, not performance claims.

## Answer
- **Expected candidates/day ≈ 12 (range ≈2–68); ≈86/week.** A single candidate
  every ~2–4h is consistent with this rate; the earlier session simply
  undersampled one regime.

_Projection only. No code/strategy changes._
