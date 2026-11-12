# Stage 9.1 — Monte Carlo Readiness Review

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** review — NO simulation performed.

## Objective

Determine whether enough data currently exists to justify Monte Carlo analysis,
expectancy modeling, risk-of-ruin modeling, and confidence-interval estimation.

## Datasets that exist today

| Dataset | Status | Use for modeling |
|---|---|---|
| Candidate/replay metrics (Stage 4/5) | Exists | **Not** a valid PnL distribution — idealized gross price/R, zero slippage, no account sizing |
| Fix/verification suites | Exists | Control evidence; not return data |
| Demo connector dry-run | Exists (fakes) | No return data |
| Forward demo journal | **Empty (0 trades)** | The only legitimate input — currently absent |

## Verdict per method

### Monte Carlo analysis
- **Not justified yet.** Requires a distribution of real demo trade outcomes
  (PnL per trade). The only candidate inputs are replay gross-R numbers with an
  explicit "idealized 0.0 slippage" label — not a real return distribution.
- What is required: ≥ 50–100 resolved **demo** trades with realized PnL.

### Expectancy modeling
- **Not justified yet.** Expectancy is a sample statistic of realized PnL.
  With 0 trades there is no sample.
- Not: ≥ 30 resolved demo trades; preferably ≥ 100 for a stable estimate.

### Risk-of-ruin modeling
- **Not justified yet.** Requires both trade PnL distribution AND the actual
  sizing/equity path. No forward equity path exists.
- Required: a forward equity series (equity_snapshots) from demo trading.

### Confidence-interval estimation
- **Justified only as methodology** (Wilson intervals are defined), but there
  is no data to apply them to. With 0 resolved trades, an interval is vacuous.
- Required: n ≥ 30 resolved trades for any meaningful interval.

## Summary

| Method | Ready today? | Minimum data required |
|---|---|---|
| Monte Carlo | No | ≥ 50–100 resolved demo trades with realized PnL |
| Expectancy | No | ≥ 30–100 resolved demo trades |
| Risk of ruin | No | trade PnL distribution + forward equity path |
| Confidence intervals | Methodology only | ≥ 30 resolved trades |

## What datasets are still required

1. Realized PnL per closed demo trade (journal `trades`).
2. Forward equity series (`equity_snapshots`).
3. Approval/execution funnel (candidates → approved → executed).
4. Spread/slippage per fill (to avoid overstating net results).

---
_Review only. No simulation performed. No code changes._
