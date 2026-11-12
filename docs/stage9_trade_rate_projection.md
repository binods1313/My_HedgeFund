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

## Estimates under the frozen strategy (refreshed 2026-11-12, full-session basis)

| Estimate | Mid | 95% range (Wilson) |
|---|---|---|
| Evaluations per day (96 bars × 16 symbols) | 1536 | — |
| Candidates per day | ≈7.5 | 1.3 – 41.6 |
| Candidates per week | ≈52 | 9 – 291 |
| Approvals per week (@85% pass-through) | ≈45 | 8 – 248 |
| Approvals per week (@50% pass-through) | ≈26 | 5 – 146 |

Basis refresh: the original projection used the early window (125 evals,
1 candidate ≈ 0.8%). Full-session journal data now stands at **205 evals,
1 candidate ≈ 0.49%** — the candidate rates above are recomputed on that
full-session basis (Wilson interval on n=205, k=1).

Assumptions:
- 16-symbol universe, M15, ~24h scanning.
- Strategy frozen; candidate probability per evaluation stays ≈0.0049.
- **Approvals/week is speculative until the first real approval clears the
  whole chain.** The pass-through (85% / 50%) is *not yet evidenced*: the one
  observed candidate passed risk but failed the pre-check under the old cap and
  never reached a human approval. Zero real Telegram approvals exist to date.
  Treat the approvals figures as planning guesses, not measurements.

Confidence note: candidate probability rests on n=205, one success; the Wilson
interval is wide. These are planning estimates, not performance claims.

## Answer
- **Expected candidates/day ≈ 7.5 (range ≈1–42); ≈52/week.** A single candidate
  every ~3–4h is consistent with this rate.

_Projection only. No code/strategy changes._
