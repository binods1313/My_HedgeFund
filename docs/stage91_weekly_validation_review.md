# Stage 9.1 — Weekly Validation Review System

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** process design.

## Weekly cadence

Each week produces `docs/demo_week_<NN>.md` from the journal
(`demo_performance_report.py`) plus a review checklist. Four named weeks:

| Week | Focus |
|---|---|
| Week 1 | Baseline + first trades; confirm process holds; first approval-rate data |
| Week 2 | Stability; compare vs week 1; first performance metrics with n≥… |
| Week 3 | Midpoint; escalation check; anomaly review |
| Week 4 | Monthly-style summary; Milestone A check (50 trades) |

## Review categories

### Performance review
- Win rate (with interval), profit factor, expectancy, gross/net profit, max
  drawdown, avg hold, spread/slippage (if recorded).

### Risk review
- Per-trade cap, aggregate cap, daily/weekly loss vs caps, XAUUSD exposure,
  open positions vs caps, drawdown vs halt threshold.

### Approval review
- Candidates → approved → executed funnel; approval rate; avg response time;
  rejects; overrides; duplicates.

### Execution review
- Executed vs approved; open vs closed; journal consistency (no orphan rows);
  fills vs entries.

### Boundary review
- Demo boundary active on every trade; fingerprint matches; no live-account
  contact; no auto execution.

### Anomaly review
- All `anomaly` events logged in the week; status (open/closed).

### Evidence completeness review
- Journal present; weekly report generated; no gaps; all required metrics
  computable.

## Review template

```markdown
# Week N Review (dates)

## Performance
- Trades closed: n (W/L)
- Win rate: p̂ ± interval
- Profit factor / expectancy / net / max drawdown
- Avg hold: h

## Risk
- Caps respected? (per-trade / aggregate / daily / weekly / XAUUSD / open / per-symbol)
- Halts/drawdown: none / triggers

## Approval
- Candidates: c | Approved: a | Executed: e
- Approval rate: a/c
- Avg response time: t

## Execution / Boundary
- Executed == approved? Journal consistent? Boundary armed on every trade?

## Anomaly / Evidence
- Anomalies: list
- Evidence complete? Report committed?

## Decisions
- Continue / pause / escalate (reason)
```

## Sign-off
Each weekly review is signed (operator + governance) and committed with the
report. It becomes part of the audit evidence bundle.

---
_Process design. No code changes._
