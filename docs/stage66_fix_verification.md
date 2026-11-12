# Stage 6.6 — Fix Verification

**Branch:** `remediation/stage66-hardening` (from `remediation/order-path-isolation` HEAD `179e427`)
**Date:** 2026-11-12 · **Status:** implementation + verification — no merge, no MT5, no execution.

Each fix is demonstrated **reproduction-first**: the same probe/harness runs
against the pre-fix baseline (`6ad56d2`, before the whole F-batch) and against
this branch. Baseline summary: **8/8 findings vulnerable**; this branch:
**0/8 findings vulnerable** (`scripts`-level harness
`stage66_repro.py`, excluded from the repo). The committed unit suites are
listed per fix below.

| # | Finding | Old result (baseline 6ad56d2) | New result (this branch) | Test name(s) |
|---|---|---|---|---|
| 1 | Stop geometry validation | `OrderIntent(side="BUY", entry=1.10, stop_loss=1.15)` passes `RiskEngine.evaluate` → approved=True (wrong-side stop accepted) | Same intent → `evaluate` returns approved=False, violation recorded; `prepare_order` rejects in Paper+Live | `test_stop_geometry.py::test_evaluate_rejects_wrong_side_or_equal_stop`, `test_prepare_rejects_wrong_side_or_equal_stop` |
| 2 | Spread gate propagation | Approval path has no spread-supply helper (`gateway_spread_points`/`approval_spread_points` absent) → spread gate never fires on approval | Approval path supplies live spread (gateway quote, or configured default in offline PAPER) and the gate blocks wide spreads; fail-closed when unavailable | `test_approval_spread_gate.py::test_signal_wide_spread_is_supplied_to_risk_and_blocks`, `test_yes_resamples_spread_and_blocks_missing_or_wide`, `test_signal_missing_or_invalid_spread_blocks_before_risk` |
| 3 | Per-symbol trade cap | `RiskLimits` lacks `max_open_trades_per_symbol`; `AccountState` has no per-symbol counts → 2 open EURUSD + 3rd approves | Cap enforced (default 2): 2 open in EURUSD blocks a 3rd; different symbol passes; missing/inconsistent counts fail closed | `test_risk_per_symbol_cap.py::test_open_positions_count_all_magics_and_apply_per_symbol_cap`, `test_missing_per_symbol_counts_for_open_positions_fails_closed`, `test_inconsistent_per_symbol_counts_fail_closed` |
| 4 | Real account-state approval inputs | Approval flow fabricates placeholder account state (hard-coded equity 100_000) → approval forgeable from guessed data | Approval path consumes broker account state / specs (`broker_account_state`, offline PAPER `risk_state`); placeholders removed; unavailable broker blocks before risk | `test_approval_realism.py::test_signal_rejects_unavailable_broker_account_before_risk`, `test_broker_account_state_counts_all_positions_and_loads_specs`, `test_broker_account_state_rejects_missing_baselines`, `test_broker_account_state_rejects_unavailable_positions` |
| 5 | OrderFingerprint | No `order_fingerprint()`; approval not bound to the exact order → any field change after approval passes | `order_fingerprint()` = sha256(symbol/side/volume/entry/stop/target/strategy_version[+sizing]); fingerprint mismatch at submit refuses; decision-id provenance checked; single-use in-memory token | `test_approval_realism.py::test_fingerprint_requires_entry_and_binds_every_order_field`, `test_changed_order_consumes_token_and_refuses_retry`, `test_changed_dispatch_quote_consumes_token_and_refuses_retry`, `test_approval_token_requires_matching_approved_risk_decision_and_is_single_use` |
| 6 | DemoExecutionBoundary | No demo boundary class; `LiveExecutor.submit` does not check `trade_mode`/fingerprint before dispatch | Boundary injected before submit and re-checked in gateway immediately before `order_send`: requires `trade_mode==0` (DEMO) + fingerprint match; denies real/contest; fails closed on unknown/unavailable; emergency-stop handled | `test_demo_execution_boundary.py::test_boundary_accepts_matching_demo`, `test_boundary_rejects_unverified_accounts`, `test_submit_requires_boundary_and_never_sends_without_it`, `test_direct_gateway_order_requires_boundary`, `test_close_refuses_non_demo_even_when_paused` |
| 7 | Transaction-safe journal writes | `Journal.transaction()` absent; submit writes position + trade in separate auto-commit statements → crash orphans a row | `Journal.transaction()` context manager; submit/close wrap position+trade+event writes atomically (paper + live); injected failure rolls all back | `test_executor_transaction.py` (5 tests, incl. `test_paper_submit_rolls_back_position_when_trade_insert_fails`, `test_journal_transaction_rolls_back_and_preserves_autocommit`), `test_live_executor_transaction.py` (8 tests, incl. `test_live_submit_rolls_back_position_when_trade_insert_fails`, `test_live_close_rolls_back_position_when_trade_update_fails`) |
| 8 | Risk-config propagation | Approval flow does not read `config.risk` (passes default `RiskLimits()`) → configured limits not applied on approval path | `ApprovalFlow` builds `RiskLimits.from_config(config.risk)` and requires the section; configured limits reach the approval path | `test_approval_risk_config.py::test_approval_flow_applies_all_configured_risk_limits`, `test_approval_flow_refuses_missing_risk_config`, `test_engine_signal_approval_applies_configured_limits` |

## Reproduction-harness result (one harness, both trees)

```
OLD 6ad56d2:  1–8 all VULNERABLE   (SUMMARY: 8/8)
NEW (this):   1–8 all FIXED        (SUMMARY: 0/8)
```

## Suites on this branch (clean worktree)

- The 8 fix-specific suites above: **105 passed, 0 failed** (in 4.2s).
- Re-verified regression context (same ancestry as the approved F-batch:
  engine ~1155 passed/19 skipped, UI+secret 492, demo/legacy/isolation 131 at
  the AC-9–11 isolated commit; unchanged by this branch — no code modified here,
  only branch creation + docs).

## Scope guard

- **No code changed** on this branch: all 8 fixes already exist in the shared
  branch ancestry (F1–F7 + F10 landed commits) — this stage creates the
  dedicated branch, re-derives the reproduction evidence, and records the
  verification matrix.
- No merge performed. No MT5 connection. No orders. No signal/strategy/
  candidate/confidence changes. No optimization.
