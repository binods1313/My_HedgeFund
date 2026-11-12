# Stage 9 — Approval Metrics Framework

**Branch:** `stage9-demo-validation` · **Date:** 2026-11-12 · **Status:** framework design — journal-only reporting, no code changes.

All metrics below are computed from journal data only. Reporting tools open the
journal read-only (`mode=ro` + `PRAGMA query_only`).

---

## Candidate metrics

| Metric | Source |
|---|---|
| Candidate count | signals/journaled candidates |
| Candidates accepted | candidates that reached the approval queue |
| Candidates rejected | candidates blocked by risk gate / invalid |
| Approval rate | accepted ÷ candidate count |

## Risk metrics

| Metric | Source |
|---|---|
| Risk rejects | risk_decisions with approved=0 (±journal events) |
| Risk overrides | approval granted despite a warning (count) |
| Duplicate blocks | events tagged duplicate/blocked |
| Emergency stops | engine state → EMERGENCY_STOP events |

## Execution metrics

| Metric | Source |
|---|---|
| Approved trades | approvals issued (human approval tokens / decision ids) |
| Executed demo trades | trades written with broker=demo |
| Open trades | positions with status OPEN |
| Closed trades | trades with status CLOSED |

## Performance metrics (already implemented by `scripts/demo_performance_report.py`)

| Metric | Source |
|---|---|
| Win rate | closed trades PnL > 0 / resolved |
| Average reward/risk | mean R (win avg / loss avg) |
| Profit factor | gross profit ÷ gross loss |
| Expectancy | mean realized PnL |
| Gross profit / gross loss | Σ winning / Σ losing PnL |
| Net profit | gross profit − gross loss (− recorded costs) |
| Max drawdown | equity_snapshots peak-to-trough |

## Operational metrics

| Metric | Source |
|---|---|
| Approvals requested | approval messages sent / pending created |
| Approvals accepted | YES handled |
| Approvals rejected | NO handled |
| Approval response time | (approve time − approval-request time) per trade |

---

## Report formats (journal-only)

### Daily
- Counts: candidates, approvals requested/accepted/rejected, executed trades,
  open/closed trades, risk rejects, duplicate blocks, emergency stops.
- Limits check: per-trade risk cap, daily loss vs 2% cap, open positions vs 5,
  per-symbol vs 2, XAUUSD vs 1.

### Weekly (→ `docs/demo_week_<NN>.md`)
- All performance metrics from `demo_performance_report.py`.
- Approval rate, avg response time, risk rejects, overrides, halts.
- Weekly loss vs 4% cap; drawdown vs 6% cap.

### Monthly
- Full metric set, monthly loss vs 8% cap, correlation/concentration
  compliance, escalation log, incident list.

---

## Scope guard
Journal-only framework. No code changes. No strategy changes.
