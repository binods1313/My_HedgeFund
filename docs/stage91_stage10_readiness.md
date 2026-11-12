# Stage 9.1 — Stage 10 Readiness Criteria

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** criteria.

Objective criteria that must hold before Stage 10 (any next phase) may begin.

---

## Minimum trade count
- **At least 200 approved demo trades executed**, with ≥ 90% resolved
  (closed). Fewer than 200 does not support robust conclusions (see
  `stage91_statistical_validation_plan.md`).

## Minimum report count
- ≥ 16 weekly reports (`demo_week_01.md` … `demo_week_16.md`), each generated
  from the journal and committed.
- ≥ 4 monthly-style summary reviews.

## Required evidence quality
- Full funnel recorded per week (candidates → approved → executed → closed).
- Σ trade has: human approval event, risk decision id, order fingerprint,
  execution event, journal row (trades/positions).
- Spread/slippage recorded (or explicitly acknowledged as unrecorded, and the
  impact stated).
- No survivorship: every submitted trade remains in the record.

## Required audit quality
- Clean journal consistency (no orphan rows; positions ↔ trades reconcile).
- Append-only event log; read-only reporting tools.
- Independent reproducible performance report from the raw journal.

## Required risk compliance
- Zero policy violations unaddressed (all halts recorded and reviewed).
- Drawdown never exceeded the 6% halt without a recorded recovery narrative.
- No live-account contact; boundary armed on every trade.
- No auto execution observed.

## Required governance evidence
- Weekly review sign-offs committed for every week.
- All incidents have records + post-mortems.
- Change records show **zero** strategy/parameter changes during validation.

## Required stability evidence
- Win rate and expectancy intervals computed per the statistical plan.
- No unresolved system instability (repeated MT5 disconnects, journal
  corruption) at the end of the window.

## Required operational maturity
- Operator consistently follows the runbook (no recurring failure modes from
  `stage91_operator_failure_modes.md`).
- Approval cadence sustainable; no fatigue incidents.

---

## Criteria states

| State | Condition |
|---|---|
| **NOT READY** | Any of: < 200 trades; live-account contact; auto execution; unaddressed control failure; strategy changed |
| **PARTIALLY READY** | ≥ 100 trades and evidence quality/audit clean, but < 200 or some reports missing |
| **READY** | All criteria above met |

---
_Criteria doc. No code changes._
