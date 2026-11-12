# Stage 9 — Release Freeze Plan

**Branch:** `stage9-demo-validation` · **Date:** 2026-11-12 · **Status:** recommendation.

## Recommendation: create `release/demo-validation`

Create branch `release/demo-validation` from the current validated state, using
only components approved at:

- **Stage 6.7 Approved State** (`remediation/stage66-hardening` — all 10
  findings FULLY FIXED, 0/10 vulnerable, 105 + 21 fix-suite tests green)
- **Stage 7 Approved State** (`stage7-controlled-demo` — demo connector + 10/10
  required tests + fake-only dry-run proof)
- **Stage 8 Approved State** (`stage8-forward-demo` — runbook, performance
  spec, metrics tool + tests)

## Included components
- `engine/executor.py`, `engine/risk.py`, `engine/approval_flow.py`,
  `engine/approval_risk.py`, `engine/journal.py`, `engine/gateway.py`,
  `engine/config.py`, `engine/account_guard.py`, `engine/equity.py`
- `engine/demo_connector.py` (Stage 7)
- `scripts/demo_performance_report.py`, `scripts/demo_dryrun.py`,
  `scripts/demo_performance_selftest.py`, `scripts/forward_test_scorer.py`
- Tests: `test_demo_connector.py`, `test_demo_execution_boundary.py`,
  `test_approval_realism.py`, `test_stop_geometry.py`,
  `test_approval_spread_gate.py`, `test_risk_per_symbol_cap.py`,
  `test_executor_transaction.py`, `test_live_executor_transaction.py`,
  `test_approval_risk_config.py`, `test_brain_mode.py`,
  `test_stage5_broker_sizing.py`, `test_demo_performance_report.py`
- Docs: `stage7_execution_design.md`, `stage7_test_plan.md`,
  `demo_session_runbook.md`, `demo_performance_spec.md`,
  `stage9_*.md` (this program)

## Excluded components
- Anything not approved under Stages 6.7/7/8 (e.g. un-integrated branches,
  experimental agents not in the approved set, any live-mode paths).
- All auto-execution code paths (none are enabled).

## Frozen components
- **Strategy logic, thresholds, indicators, candidate generation, confidence
  scoring, weighting, filtering, symbol selection, risk scoring algorithms**
  are frozen for the duration of validation.
- The demo connector, risk gates, boundary, and journal must remain unchanged
  unless a critical safety issue is found (then: fix → re-verify → record).

## Branch protection recommendations
- `release/demo-validation`: no force-push; requires review for any change.
- Do not merge `release/demo-validation` into any other branch during the
  validation window except by explicit governance approval.

## Merge policy
- During validation: **no merges** of new feature/optimization work into
  `release/demo-validation`.
- Only validated, safety-relevant fixes (approved by governance) may be added,
  and only as explicit change records.

## Change control rules
- Any change to frozen components requires a written change record: purpose,
  risk note, re-verification (clean-worktree suites + dry-run), and approval.
- Any change that touches candidate generation, confidence, or strategy
  **invalidates the forward test** and is prohibited during validation.

## Requirements during validation phase
- No strategy modifications.
- Journal every trade; report weekly.
- All approvals human-gated (approve_first).
- Demo account only.
- On any critical safety issue: stop, record, escalate, fix only via change
  control, re-verify, then resume.

---
_Recommendation. No branch created or merged by this document._
