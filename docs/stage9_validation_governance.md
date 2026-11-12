# Stage 9 — Validation Governance

**Branch:** `stage9-demo-validation` · **Date:** 2026-11-12 · **Status:** governance rules.

## What changes are allowed
- Safety-critical fixes only, and only via the Stage 9 change-control record
  (purpose, risk note, clean-worktree re-verification, approval).
- Documentation/framework updates that do not touch frozen components.
- Adding evidence/report artifacts from the journal.

## What changes are prohibited
- Any strategy modification, threshold/indicator/parameter change, candidate
  generation change, confidence-scoring change, weighting/filtering change.
- Symbol selection or risk-scoring algorithm changes.
- New indicators, optimization routines, signal tuning, or ML modifications.
- Enabling auto execution or touching a live account.

## How findings are recorded
- Findings are written to the weekly/monthly report docs and the journal
  (events with a `finding` category). Each finding: date, symbol, context,
  evidence, status.

## How anomalies are recorded
- Anomalies (unexpected journal state, quote anomalies, approval irregularities)
  are journaled as `anomaly` events with full context, then reviewed at the
  next weekly review.

## How incidents are recorded
- Incidents (control failures, boundary concerns, live-account contact risk,
  unknown order fate) are raised as `incident` events at Level 3 escalation,
  stop trading, and form a permanent audit record.

## How emergency stops are reviewed
- Each emergency stop is reviewed: cause, event log, equity snapshot, and the
  recovery narrative. Reviewed at the next weekly governance meeting; sign-off
  recorded.

## How weekly reviews are conducted
- Generate `demo_week_<NN>.md` from the journal (performance report + session
  notes). Compare vs previous week. Check all policy caps. Record decisions.
- Milestone checkpoints at weeks 4, 8, 16 (50/100/200 trades).

## How monthly reviews are conducted
- Full metric set, monthly loss vs 8% cap, correlation/concentration compliance,
  escalation log, incidents, and the preservation of the audit bundle.

## How audit evidence is preserved
- Journal DB is read-only to all reporting tools; never written by them.
- Weekly/monthly reports + review notes + change records are committed to the
  validation branch as immutable evidence.
- Monthly archive: journal copy + all reports + governance sign-offs.

---
_Governance rules. No code changes._
