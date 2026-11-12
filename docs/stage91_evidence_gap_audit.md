# Stage 9.1 — Evidence Gap Audit

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** audit — no code changes.

## What evidence exists

| Stage | Evidence | Form |
|---|---|---|
| 4 — Research layer | Agent 01–10 verdict metrics per symbol (EURUSD/GBPUSD/AUDUSD/USDJPY pilots, XAUUSD phase-C legacy); PIT audit + replay integration tests; brain-shadow replay files; agent03 validation (3300 scans) | JSON artifacts + tests |
| 5 — Candidate system | Stage5 strategy dry-run; broker-aware sizing tests; candidate-tier1 experiments (EURUSD, gross price/R mechanics) | JSON + tests |
| 6 — Audit program | Findings F1–F10 reproduced; design docs; verification verdicts | docs |
| 6.6 — Verification | 8 fix suites 105 pass; fix verification matrix | docs + tests |
| 6.7 — Independent re-audit | 0/10 findings vulnerable (clean worktree); 10-finding harness | docs + harness |
| 7 — Demo connector | Dry-run proof on fakes (payload mapping, journal rows, broker request); 10/10 connector tests | docs + script + tests |
| 8 — Evidence framework | Runbook, performance spec, performance-report tool (selftest 3/3) | docs + script + tests |
| 9 — Validation program | Risk policy, symbol exposure review, metrics framework, validation plan, release freeze, governance, readiness assessment | docs |

## What evidence is missing

- **Real demo execution record.** There are **0 approved demo trades** to date.
  Every execution claim rests on a fake-gateway dry-run.
- **Spread cost and slippage journaling.** Neither is recorded; the performance
  report explicitly flags both as "not recorded".
- **XAUUSD candidate replay evidence.** Only phase-C legacy metrics exist; no
  candidate-tier1 replay for XAUUSD.
- **Multi-week/multi-month journal series.** No weekly reports exist yet.
- **Calibration evidence.** Confidence scores are uncalibrated (no forward
  distribution to compare against).

## What assumptions remain unproven

- That approved candidates will execute at the modeled entry (fills, spread,
  slippage unknown).
- That human approval cadence supports 50/100/200 trades in a reasonable period.
- That the demo broker's fills/state match the journaled simulation.
- That the operator will follow the runbook without error (see
  `stage91_operator_failure_modes.md`).

## Claims relying on replay testing

- Candidate generation rates, directional shares, avg confidence (Stage 4/5).
- Gross price/R mechanics (candidate-tier1, idealized zero slippage).
- PIT correctness (no look-ahead in fixture replay).

## Claims relying on dry-run testing

- Demo connector path works end-to-end (payload mapping, journal rows, broker
  request) — on **fakes**.

## Claims requiring forward validation

- Real fills and realized PnL.
- Spread cost and slippage magnitude.
- Win rate, profit factor, expectancy, drawdown in a live demo session.
- Operational behavior under real approval cadence and real broker responses.

## Classification

- **GREEN** — engineering/control evidence: complete and verified (0/10
  findings; 115+ suite tests; dry-run proof).
- **YELLOW** — forward performance evidence: absent but expected; the demo
  session is the collection mechanism. No blocker, but no claim of forward
  performance may be made yet.
- **RED** — none currently. (Would be triggered by a live-account contact,
  auto execution, or control failure.)

---
_Audit only. No code changes._
