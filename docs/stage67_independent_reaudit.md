# Stage 6.7 — Independent Re-Audit

**Branch:** `remediation/stage66-hardening` @ commit `203edec`
**Date:** 2026-11-12 · **Status:** independent verification only — no code modified, no merge, no MT5, no execution.

This audit re-runs **every Stage 6.5 finding** against the implemented branch.
It does not rely on the Stage 6.6 verification doc; all probes were run afresh
in a **clean worktree** (`git worktree add … 203edec`, 0 dirty files) with
the repo's own venv.

## Method

- One Python harness (10 probes, one per finding) executed in the clean
  worktree; each probe exercises the exact original reproduction.
- Dedicated fix suites also run in the same clean worktree:
  `test_stop_geometry.py`, `test_approval_spread_gate.py`,
  `test_risk_per_symbol_cap.py`, `test_approval_realism.py`,
  `test_approval_risk_config.py`, `test_executor_transaction.py`,
  `test_live_executor_transaction.py`, `test_demo_execution_boundary.py`,
  `test_brain_mode.py`, `test_stage5_broker_sizing.py`.

## Verdict table

| # | Finding | Verdict | Reproduction steps / evidence | Residual risk |
|---|---|---|---|---|
| 1 | Risk approval forgeable | **C — FULLY FIXED** | Harness: bare `True` rejected ("a bare True is not risk approval"); unbound `RiskApproval(approved=True, decision_id="", fingerprint="")` rejected (journal-backed risk + human approval required). Executor `_check_risk` demands a `RiskApproval` with journal-verifiable `decision_id` + fingerprint | Approval cannot be forged from placeholder inputs; still requires a real journal |
| 2 | Wrong-side stop accepted | **C — FULLY FIXED** | Harness: `OrderIntent(BUY, entry=1.10, stop=1.15)` → `evaluate(approved=False)` (geometry violation). `stop_geometry_ok` enforced in `RiskEngine.evaluate` and `prepare_order` (Paper+Live) | None; only invalid plans change behavior |
| 3 | Missing per-symbol trade cap | **C — FULLY FIXED** | Harness: `RiskLimits.max_open_trades_per_symbol` (default 2) exists; `AccountState.open_trades_per_symbol={"EURUSD":2}` + new EURUSD intent → `evaluate(approved=False)`. Missing/inconsistent counts fail closed | None |
| 4 | Spread not passed into approval | **C — FULLY FIXED** | Harness: `gateway_spread_points`/`approval_spread_points` present; wide-spread intent (200 vs cap 30) → `evaluate(approved=False)`. Suite `test_approval_spread_gate.py` proves approval path supplies live spread (or paper default) and blocks missing/wide | Paper-mode samples `default_max_spread_points` when gateway is None (documented deviation) |
| 5 | ApprovalFlow unsafe | **C — FULLY FIXED** | Harness: no placeholder equity (`100_000`) in `approval_flow.py`; flow uses `evaluate_approval` (broker account state + broker spec). `test_approval_realism.py` covers unavailable broker → blocked before risk | Requires gateway/paper-account availability; fails closed otherwise |
| 6 | Journal/execution transaction boundary | **C — FULLY FIXED** | Harness: `Journal.transaction()` present. Suites `test_executor_transaction.py` (5) + `test_live_executor_transaction.py` (8) prove paper+live submit/close wrap position+trade+event writes atomically; injected failures roll back | None; non-atomic callers keep auto-commit (rollback path preserved) |
| 7 | Demo isolation gap | **C — FULLY FIXED** | Harness: `DemoExecutionBoundary` present, injected before submit and re-checked in gateway before `order_send`. `test_demo_execution_boundary.py` proves demo+match pass; real/contest/unknown/fingerprint-mismatch denied; close also gated | MT5-switch atomicity (race window = one MT5 call; double-enforced; documented residual) |
| 8 | Stage5 sizing not broker-aware | **C — FULLY FIXED** | Harness: `OrderRequest.sizing` exists; `sizing="shadow_non_broker"` rejected at submit. `test_stage5_broker_sizing.py` (4 tests) proves broker-aware `LotSizer` path tags `sizing="broker"` and records lots; standalone entry falls back to `shadow_non_broker` and is rejected until re-sized | Standalone Stage5 entry point does not auto-obtain engine/equity (documented partial scope) |
| 9 | Brain enablement ambiguity | **C — FULLY FIXED** | `BrainSettings.mode: Literal["none","shadow","primary"]` default `"none"`; legacy `enabled`/`shadow_enabled` rejected; `build_engine` fails (`ValueError: …isolation`) for `shadow`/`primary` before journal creation. `test_brain_mode.py` (11 tests incl. `test_unavailable_modes_fail_before_terminal_access`) | shadow/primary intentionally unavailable until research/order-path isolation resolved (config-only scope) |
| 10 | Risk config propagation | **C — FULLY FIXED** | Harness: `RiskLimits.from_config` applied in `ApprovalFlow`; missing risk section rejected (`ApprovalError`). `test_approval_risk_config.py` proves all configured limits reach approval path | None |

## Suite evidence (clean worktree @ 203edec)

- 8 fix-specific suites: **105 passed, 0 failed**.
- F8+F9 suites: **21 passed, 0 failed** (`test_brain_mode.py` + `test_stage5_broker_sizing.py`).
- Audit harness: **0/10 vulnerable** on the implemented branch.

## Scope guard
No code modified. No merge. No MT5 connection. No orders. No execution. No
signal/strategy/candidate/confidence changes. No optimization. Verification only.
