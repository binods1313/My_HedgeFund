# Stage 9.1 — Independent Auditor Handoff Package

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** spec.

Assumption: a third-party auditor arrives ~90 days from the start of forward
demo validation.

---

## What evidence will be provided

- The journal SQLite database (read-only copy) with all tables listed in
  `stage91_journal_data_dictionary.md`.
- All weekly/monthly reports (`docs/demo_week_<NN>.md` and summaries).
- All review checklists and sign-offs (weekly governance reviews).
- All incident records and post-mortems.
- All change records (Stage 9 change control).
- Branch state: `release/demo-validation` + all prior stage branches (6.7, 7,
  8, 9, 9.1).
- The dry-run proof artifact (`scripts/demo_dryrun.py` output captured at
  session start).

## What reports must exist
- Weeks 1–4 reports minimum before any claim of a complete month.
- Monthly validation review with full metrics.
- Evidence gap audit update (stage 9.1) if claims changed.

## What journal exports must exist
- `trades` full export (all closed/open).
- `positions` consistency export.
- `risk_decisions` export (approvals/rejects with fingerprints).
- `events` export (all categories) — append-only.
- `equity_snapshots` export.

## How validation claims will be supported
- Every claim maps to a journal table and a report line.
- Approval grounding: human token + decision id + fingerprint per executed
  trade.
- Demo isolation: boundary events showing trade_mode=0 + fingerprint on each
  trade.
- No auto execution: every executed trade has a matching human approval event.
- Statistical claims follow `stage91_statistical_validation_plan.md` (n,
  intervals, funnel).

## What evidence would invalidate claims
- Any executed trade without a matching human approval (auto execution).
- Any trade against a non-demo account (boundary breach).
- Journal gaps or inconsistent positions/trades.
- Un-annotated strategy/parameter changes during validation (breaks the frozen
  assumption).
- Dropped/cherry-picked trades (survivorship).

## What evidence would strengthen confidence
- Full funnel (candidates → approved → executed → closed) for every week.
- Pre-registered symbol set and approval policy.
- Market data (quotes) retained alongside fills to substantiate spread claims.
- Independent replication of the performance report from the raw journal (the
  auditor can run `scripts/demo_performance_report.py` themselves).
- Timestamped sign-offs on every weekly review.

---
_Package spec. No code changes._
