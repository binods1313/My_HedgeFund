# Stage 7 — Test Plan

**Branch:** `stage7-controlled-demo` · **Date:** 2026-11-12 · **Status:** tests written and green (dry-run; no MT5).

## Required tests (10/10) — `tests/test_engine/test_demo_connector.py`

| # | Required | Test | Assertion |
|---|---|---|---|
| 1 | Demo account accepted | `test_demo_account_accepted` | broker request issued; position row (ticket 9001) in journal; trades row OPEN |
| 2 | Real account rejected | `test_real_account_rejected` | trade_mode=2 → rejected on approve→submit; **no broker request** |
| 3 | Contest account rejected | `test_contest_account_rejected` | trade_mode=1 → rejected; **no broker request** |
| 4 | Fingerprint mismatch rejected | `test_fingerprint_mismatch_rejected` | account login differs from expected → rejected; **no broker request** |
| 5 | Wrong-side stop rejected | `test_wrong_side_stop_rejected` | BUY with sl>entry → ExecutionRejected at prepare |
| 6 | Spread violation rejected | `test_spread_violation_rejected` | 500-point spread vs 30 cap → risk gate rejects; **no broker request** |
| 7 | Per-symbol cap rejected | `test_per_symbol_cap_rejected` | 2 open EURUSD → 3rd candidate rejected; **no broker request** |
| 8 | Emergency stop blocks | `test_emergency_stop_blocks` | state=EMERGENCY_STOP → blocked at candidate; **no broker request** |
| 9 | Journal rollback | `test_journal_rollback` | injected `trades` insert failure → approve fails; no position/trade/fill-event rows persist |
| 10 | Duplicate approval blocked | `test_duplicate_approval_blocked` | second approve on same trade_id → DemoConnectorError("duplicate approval blocked") |

## Result

```
10 passed in 0.71s
```

## Additional verification

- `scripts/demo_dryrun.py` (fake gateway, real engine components) proves the
  end-to-end payload mapping, approval objects, journal rows, and captured
  broker request — exit 0, no MT5 involved.
- Design: `docs/stage7_execution_design.md`.

## Scope guard
No merge. No MT5 connection. No real orders. No execution. No auto mode. Dry-run only.
