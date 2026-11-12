# Stage 7 — Controlled Demo Execution Design

**Branch:** `stage7-controlled-demo` · **Date:** 2026-11-12 · **Status:** design + dry-run (no MT5, no execution).

## Objective

Prove that a demo trade **could** be sent safely — without actually sending one.
Wire `Stage5 Candidate → Approval Queue → DemoExecutionBoundary → MT5 Demo Executor → Journal`
for **approved demo trades only**, using the already-hardened components
(F1–F10 verified). Human approval is mandatory; no auto execution.

## Complete flow

```
 Stage5 Candidate (symbol, side, entry, sl, tp, lot)
   │
   ▼
 [1] prepare_order → OrderRequest
      • stop geometry validated (BUY sl<entry / SELL sl>entry)
      • entry required (no placeholder)
      • strategy_version bound
   │
   ▼
 [2] RiskEngine.evaluate_approval (live broker state)
      • broker_account_state: equity, start-of-day, peak, live positions
      • per-trade risk % cap
      • per-symbol cap (2 default)
      • total exposure, daily loss, drawdown
      • spread gate (live quote; fail-closed if unavailable)
      • emergency halt (engine halted → block)
      → decision + risk_decision_id (journaled)
   │
   ▼
 [3] Approval queue (PendingTrade)
      • fingerprint-bound (order_fingerprint)
      • risk_decision_id recorded
      • duplicate trade_id rejected at store
      • HUMAN APPROVAL REQUIRED (approve_first) — no auto path
   │
   ▼
 [4] approve_and_submit (applies approved trade)
      • fingerprint re-verified (stale/missing → block)
      • duplicate approval blocked (single-use)
      • spread re-sampled; gate re-checked
      • risk re-evaluated on the exact order
      • human approval token issued (in-memory; journal-bound)
   │
   ▼
 [5] DemoExecutionBoundary.verify()
      • account_info() fresh (never cached)
      • trade_mode == 0 (DEMO) else reject (real=2, contest=1)
      • fingerprint(login, server, currency) matches expected
      • fail closed on any unknown/missing
      (verified again inside gateway immediately before order_send)
   │
   ▼
 [6] LiveExecutor.submit (MT5 demo executor)
      • journal-backed RiskApproval + human token consumed (single-use)
      • state gate (EMERGENCY_STOP / PAUSED → block)
      • structural invalidation guard
      • broker request built (symbol/volume/type/price/sl/tp/comment/magic)
   │
   ▼
 [7] Journal (transaction-safe)
      • BEGIN IMMEDIATE … COMMIT/ROLLBACK
      • position row + trades row + events/lifecycle written atomically
      • crash/failure → full rollback (no orphaned rows)
   │
   ▼
 [8] Position tracking → Close
      • demo boundary re-checked before close (even when paused)
      • gateway.close_position
      • journal delete_position + trades status CLOSED atomically
```

## Fail-closed contract (Phase 2)

The connector (`engine/demo_connector.py::DemoConnector`) refuses to **construct**
if any mandatory gate is missing:

| Gate | Enforced at |
|---|---|
| DemoExecutionBoundary | construction (executor.demo_boundary must exist) + verify() before submit |
| OrderFingerprint | order bind at candidate + re-check at approve + executor `_check_risk` |
| RiskEngine | construction (must share journal) + evaluate_approval before queue |
| Per-symbol caps | RiskEngine.evaluate (live positions) |
| Emergency stop | state machine + executor `_check_state` |

No configuration can relax these; a missing piece raises `DemoConnectorError`
before any broker request is possible.

## Phase 3 — no auto execution

- Execution mode remains **approve_first**.
- The connector has **no** auto-approvediber path: `approve_and_submit` is the
  only submit entry and it requires an existing, human-approved pending trade.
- `engine/__main__.py` startup guard remains (`brain.mode` and execution mode
  guards are untouched; no auto mode is enabled).

## Dry-run (Phase 5) — `scripts/demo_dryrun.py`

Runs the entire pipeline against **fakes only**:

- `FakeGateway` — demo account (trade_mode=0, fingerprint match), records every
  broker request; never connects to MT5.
- Real `Journal` (temp sqlite), real `RiskEngine`/`RiskLimits`, real
  `DemoExecutionBoundary`, real `LiveExecutor` (all actual engine code).

It prints: payload mapping (OrderRequest → broker dict), approval object +
fingerprint + decision id, journal rows (positions/trades/events), the captured
broker request, and a proof predicate. Exit 0 = proof holds.

## Scope guard
No merge. No MT5 connection. No real orders. No execution. No auto mode. No
signal/strategy/candidate/confidence changes. No optimization. Dry-run only.
