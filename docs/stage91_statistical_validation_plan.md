# Stage 9.1 — Forward Test Statistical Validation Plan

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** methodology — no code changes, no profitability estimates.

This plan establishes what can be **scientifically** concluded from a forward
demo sample. It deliberately does **not** estimate profitability; it defines
validity and confidence.

---

## Confidence intervals

For a binary outcome (win/loss per resolved trade), the **Wilson score interval**
is recommended for the win rate:

```
p̂ ± z·√( p̂(1−p̂)/n + z²/(4n²) ) / (1 + z²/n)
```

- z = 1.96 for 95% confidence.
- With n = 50: half-width ≈ ±11–14 percentage points near p̂=0.5.
- With n = 200: half-width ≈ ±7 points.
- With n = 500: half-width ≈ ±4.4 points.

For PnL-based metrics (expectancy, profit factor), report means with standard
error and a 95% t-interval; do not treat the sample mean as the true value.

## Sample size limitations

| n | 95% CI half-width on p̂=0.5 | Minimum useful conclusion |
|---|---|---|
| 50 | ≈ ±13.9 | Directional sign only, very coarse |
| 100 | ≈ ±9.8 | Coarse rate band; identify gross anomalies |
| 200 | ≈ ±6.9 | Moderate precision; reliable win-rate band |
| 500 | ≈ ±4.4 | Useful effect-size estimation |

With fewer than ~30 resolved trades the win-rate estimate is essentially
uninformative; report it with the interval or not at all.

## Minimum useful conclusions

- At **50**: whether the win rate is ≥ 30% vs ≤ 70% (coarse); whether the
  process is operating at all (fills, approvals, journaling).
- At **100**: win-rate band ±10; detect large deviations from any working
  hypothesis.
- At **200**: win-rate band ±7; expectancy sign with a meaningful interval.
- At **500**: win-rate band ±4.4; the first defensible edge calibration.

## Invalid conclusions

- Claiming "the strategy is profitable" from any sample < ~100 trades.
- Treating the demo forward record as proof of live performance (demo fills,
  liquidity, and slippage differ).
- Combining replay results with forward results in a single statistic.
- Dropping losing trades from the sample (cherry-picking).
- Concluding no edge exists from a small sample (underpowered).

## Bias risks

- **Survivorship bias:** if symbols/trades are dropped after losses, the
  sample is biased. Fix: pre-register the symbol set and include every
  submitted trade.
- **Look-ahead bias:** using data available after the bar to decide entry.
  Mitigated by PIT replay (verified) and by forward execution using only live
  data at decision time.
- **Operator bias:** the human chooses which candidates to approve. If approval
  is not random, the sample reflects **operator-selected** trades, not the raw
  candidate stream. Record the approval decision and reason; publish
  candidate→approved→executed funnel so the selection is visible.

## What can legitimately be claimed

- After 50: "we operated a controlled demo session; control functions held;
  the resolved win rate was X% with a wide interval."
- After 100: "the demo win rate is consistent with p in [L, U] at 95%."
- After 200: "expectancy is estimated as E±SE; the record is stable across the
  weeks reviewed."
- After 500: "the forward demo evidence supports/does not support the
  hypothesis of a positive edge; the estimated win rate is p̂±4.4."

## Guidance for report writers

- Always report n, the interval, and the funnel (candidates/approved/executed).
- Separate **control evidence** (process held) from **performance evidence**
  (PnL) — the two must never be conflated.

---
_Methodology only. No code changes. No strategy changes._
