# Demo Session Runbook

**Branch:** `stage8-forward-demo` · **Date:** 2026-11-12 · **Status:** operator guide — evidence collection only.

This runbook governs a **real demo trading session**: `approve_first`,
demo-only, every trade requires human approval, no auto execution, no strategy
changes, no tuning. The operator (you) is the only execution authority.

---

## 1. Startup

### Preconditions
- MT5 demo account available (`trade_mode=0`). Confirm login/server/currency:
  `Get-LocalUser`/terminal account info; the expected fingerprint must match the
  `DemoExecutionBoundary` configuration.
- Journal DB path known (default `data/engine_<...>.db`).
- The engine starts in `approve_first`; no auto mode exists.

### Steps
1. Start the terminal app (Hermes desktop) so the engine can talk to MT5.
2. Launch the engine:
   ```
   .venv\Scripts\python -m engine --mode PAPER --demo
   ```
   (Use the exact startup command established for the deployment; the key
   invariants are: **demo only**, **approve_first**, **no auto**.)
3. Verify startup logs:
   - gateway connected, account readable, `trade_mode=0`;
   - `DemExecutionBoundary` armed (fingerprint match);
   - state = `IDLE` (not `EMERGENCY_STOP`, not `PAUSED`).

### First-trade dry check
Before approving any real demo trade, run the Stage 7 dry-run:
```
.venv\Scripts\python scripts/demo_dryrun.py
```
It must print `PROOF: ... -> True`. If not, **do not trade** — investigate.

---

## 2. Approval workflow

Every trade requires explicit human approval. Nothing executes automatically.

1. A Stage5 candidate is risk-evaluated and enters the **approval queue**
   (PendingTrade, fingerprint-bound). The operator receives an approval request
   (Telegram message / UI).
2. **Review** the candidate: symbol, side, entry, SL, TP, lot, spread, risk %.
3. **Approve only if** you accept the trade. The system then:
   - re-evaluates risk on the live account state,
   - re-checks spread and stop geometry,
   - verifies the demo boundary (trade_mode + fingerprint),
   - submits via the demo-gated executor,
   - journals position + trade + events atomically.
4. **Reject** (NO) otherwise; the pending trade is cancelled, no broker call.

> Duplicate approvals are blocked (single-use token). If your approval is
> denied with "duplicate approval blocked", the trade already executed — check
> the journal before retrying.

---

## 3. Emergency stop

- **Trigger:** the engine enters `EMERGENCY_STOP` (risk breach, drawdown,
  daily-loss limit, manual halt, or gateway `HALT` outcome).
- **Effect:** new submissions are blocked. Existing open positions can still
  be **closed** (risk reduction is always permitted).
- **Operator action:**
  1. Do not approve new trades while halted.
  2. Decide whether to close open positions to reduce exposure; closing is
     allowed and recommended if risk is elevated.
  3. The halt persists until a human clears it (`clear_manual_halt`). A
     daily-loss halt clears automatically only at the next trading day.

---

## 4. Recovery

1. Identify the halt reason from the journal (`events` category `risk`,
   `executor`, `gateway`).
2. Verify the journal is consistent (no orphaned positions/trades — the
   transaction boundary guarantees this).
3. Only after the cause is understood: clear the halt (operator action),
   re-run the Stage 7 dry-run, and resume from `IDLE`.

> Never retry a failed broker dispatch blindly. Ambiguous broker outcomes
> require reconciliation — not an automatic retry.

---

## 5. Shutdown

1. **Stop approving** new trades and let pending approvals expire/reject.
2. Close any open positions you want closed (demo; optional but recommended
   for a clean session boundary).
3. Stop the engine cleanly; verify graceful shutdown logs.
4. Run the weekly evidence collection:
   ```
   .venv\Scripts\python -m scripts.demo_performance_report --db <journal.db>
   ```
5. Attach the report output to `docs/demo_week_<NN>.md`.

---

## Rules (non-negotiable)

- No strategy modification. No optimization. No weight/confidence tuning.
- No auto execution. `approve_first` always.
- Demo only — never a live account.
- Evidence collection only: journal every trade; report weekly.

_Operator guide. No code changes implied._
