# Stage 9 — Forward Validation Plan

**Branch:** `stage9-demo-validation` · **Date:** 2026-11-12 · **Status:** plan — evidence collection.

Goal: collect statistically meaningful forward demo evidence under controlled
human approval and risk governance. Milestones are defined by approved trade
count. No optimization at any point.

---

## Milestone A — 50 Approved Demo Trades

**Required evidence**
- Journal with ≥ 50 executed demo trades (all `approve_first`, human-approved).
- Weekly reports `demo_week_01..04.md` generated from the journal.
- Demo boundary: account fingerprint + trade_mode=0 verified on every trade.

**Required metrics**
- Base rates: win rate, profit factor, expectancy, gross/net profit, max
  drawdown, avg hold, spread/slippage (if recorded).

**Review checklist**
- Demo-account-only confirmed.
- No auto execution; every trade had an explicit approval.
- No limit breaches unaddressed; all halts recorded.

**Pass conditions**
- ≥ 50 approved demo trades executed.
- Zero live-account touches; no control failures.
- Recorded metrics complete and internally consistent.

**Warning conditions**
- High risk rejects (> 50% of candidates) → review data quality, not strategy.
- Concentration breach (XAUUSD > 1 open, or any symbol > 2 open).
- Drawdown approaching 6% but < 6%.

**Failure conditions**
- Any live-account contact or boundary bypass.
- Auto execution observed.
- Unreconciled journal inconsistency.

## Milestone B — 100 Approved Demo Trades

**Required evidence** — journal ≥ 100 executed demo trades; 8 weekly reports;
midpoint review note.

**Required metrics** — same set; now split by symbol (FX vs XAUUSD), and by
week for stability.

**Pass conditions**
- ≥ 100 approved demo trades; consistent controls.
- No strategy modification occurred (diff frozen).
- Weekly report stream uninterrupted since start.

**Warning conditions**
- Win rate/profit factor trending negative for ≥ 4 consecutive weeks.
- Approval rate < 40% with health risk rejects.

**Failure conditions**
- Unresolved control or boundary anomaly.
- Any threshold/config change not covered by a change record.

## Milestone C — 200 Approved Demo Trades

**Required evidence** — journal ≥ 200 executed demo trades; 16 weekly reports;
full monthly review.

**Required metrics** — full performance + operational set; confidence interval
on win rate; per-symbol risk share.

**Pass conditions**
- ≥ 200 approved demo trades.
- No live-capital exposure; all approvals human-gated.
- Complete preserved audit trail.

**Warning conditions**
- Drawdown ≥ 6% (halt) without a clean recovery narrative.
- XAUUSD share of aggregate risk > 1.5% repeatedly.

**Failure conditions**
- Any breach of the demo-only boundary, auto execution, or a control failure.

---

## Weekly report procedures

- Week 1 → `docs/demo_week_01.md`: run `demo_performance_report.py --weeks 1`;
  add session notes (trades, approvals, halts).
- Week 2 → `demo_week_02.md`; compare vs week 1.
- Week 3 → `demo_week_03.md`; midpoint review checklist.
- Week 4 → `demo_week_04.md`; monthly review + readiness note for Milestone A.

Only the journal and the operator's session log are used. No strategy or
parameter changes are permitted during validation.

---

## Scope guard
Evidence collection only; no optimization, no strategy modification, no code
changes for tuning.
