# Stage 9.1 — Independent Self-Critique

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** adversarial review.

## What could still fail?

- **The human pipeline.** The entire validation depends on an operator
  actually running sessions, approving trades, and following the runbook. If
  the operator is unavailable, nothing is collected.
- **The demo broker differs from reality.** Demo fills/liquidity/slippage are
  not live-market behavior; conclusions may not transfer.
- **Calibration.** Confidence scores are uncalibrated; the forward record may
  reveal the "confidence" field carries little predictive value (that is fine
  for validation, but a claim must not be built on confidence).
- **Spread/slippage unrecorded.** Two of the twelve Stage 8 metrics are
  currently impossible to compute from the journal; if never recorded, the
  "net" performance will be overstated.

## What has not actually been proven?

- That the connector's fetch-only proof equals a real send. It proves the path
  *would* work structurally; it does not prove real fills, retcodes, or broker
  behavior.
- That the engine will behave identically with a real MT5 gateway (the dry run
  used a fake gateway end-to-end).
- That 50/100/200 trades are achievable in reasonable time (approval cadence
  is a human variable).
- Any forward performance number — there are **zero** demo trades.

## What is being assumed?

- The operator will approve in good faith and record honestly.
- The journal is the complete truth (no out-of-band activity).
- The demo account stays the same account for the whole validation.
- No environment change (MT5 version, broker server, machine) alters behavior
  mid-validation.

## What evidence is strongest?

- The fix/verification suites and the 0/10 re-audit (engineering controls).
- The transactional journal boundary (no orphan rows under injected failure).
- The demo boundary + fingerprint gates (mode and account verification).
- The single-use approval tokens (duplicate/stale protection).

## What evidence is weakest?

- All forward performance evidence (none exists).
- XAUUSD controls (resting on legacy metrics and instrument reasoning, not
  forward data).
- Spread/slippage metrics (not recorded).

## What could invalidate the validation program?

- Any strategy/parameter change during the window.
- Any live-account contact or auto-execution observed.
- Journal gaps/corruption or non-read-only reporting.
- Operator cherry-picking (dropping losing trades).
- Mixed accounts (different demo accounts across the window).

## What could create false confidence?

- Citing the dry-run as "execution" evidence.
- Citing replay gross-R as a performance baseline.
- Reporting win rate without the interval or sample size (n=4 → "75% win
  rate" is meaningless).
- Treating demo results as live-market results.

---
_Adversarial review only. No code changes._
