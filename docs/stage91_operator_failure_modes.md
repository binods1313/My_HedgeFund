# Stage 9.1 — Operator Failure Modes

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** analysis — no implementation changes.

Every place a human operator can create risk, with likelihood / impact /
detectability / recovery / prevention.

---

## 1. Accidental approval
- **Likelihood:** Medium
- **Impact:** An unintended trade is executed (demo; no live capital, but it
  distorts the evidence record).
- **Detectability:** High — journal has the approval event; UI may confirm.
- **Recovery:** Close the position immediately (demo close allowed); record the
  incident; annotate the trade in the weekly review.
- **Preventive controls:** Require a confirmation step on approval (e.g. a
  second click / explicit text); show a prominent summary (symbol, side, SL,
  TP, lot, risk%) on the approval screen; confirmation delay.

## 2. Approval fatigue
- **Likelihood:** Medium–High as session stretches.
- **Impact:** Approvals become cursory → risk of approving a candidate that
  violates a limit or is misread.
- **Detectability:** Monitor approval response time trend; count approvals in
  rapid succession.
- **Recovery:** Pause trading; review recent approvals; if a limit breach is
  found, close/reverse as appropriate and record.
- **Preventive controls:** Session caps (max approvals per sitting); mandatory
  breaks; dashboard shows current risk status before each approval; auto-block
  when limits are near.

## 3. Duplicate approval
- **Likelihood:** Low–Medium.
- **Impact:** Attempted double-execution of the same trade.
- **Detectability:** High — the system blocks duplicates (single-use token;
  "duplicate approval blocked"); journaled.
- **Recovery:** None needed if blocked; verify no second order was sent.
- **Preventive controls:** Single-use approval tokens (already implemented);
  clear "already processed" state in UI.

## 4. Incorrect MT5 account
- **Likelihood:** Low.
- **Impact:** Potentially sending orders to the wrong account (real vs demo).
- **Detectability:** High — DemoExecutionBoundary verifies trade_mode=0 +
  fingerprint on every submit; mismatch blocks.
- **Recovery:** Boundary blocks before any order; record the incident; confirm
  the intended account fingerprint before resuming.
- **Preventive controls:** Boundary is mandatory; startup verification prints
  the account fingerprint; never configure a real account in the demo session.

## 5. Logging failures
- **Likelihood:** Low.
- **Impact:** Missing evidence → gaps in the record.
- **Detectability:** Medium — journal size/report completeness checked weekly.
- **Recovery:** Reconstruct from remaining events; flag the gap in the review;
  verify disk space and journal path.
- **Preventive controls:** Write-ahead journal; read-only reporting tools;
  weekly completeness check.

## 6. Missed notifications
- **Likelihood:** Medium.
- **Impact:** A candidate waits; approvals delay; or an alert (e.g. halt) is
  not seen.
- **Detectability:** Medium — approval response-time metrics; halt events.
- **Recovery:** Check the approval queue and strategy state before continuing;
  if halted, follow the halt procedure.
- **Preventive controls:** Redundant notification channel; periodic status
  check; visible dashboard alerts.

## 7. Restart mistakes
- **Likelihood:** Medium.
- **Impact:** Engine restarts into the wrong mode/account, or resumes with a
  stale state.
- **Detectability:** High — startup logs show mode and account fingerprint;
  state machine.
- **Recovery:** Verify startup invariants (demo-only, approve_first, IDLE);
  re-run the dry-run proof; confirm journal not opened read-write by a report
  tool.
- **Preventive controls:** Startup checklist in runbook; verify account
  fingerprint and trade_mode at launch.

## 8. Incorrect trade interpretation
- **Likelihood:** Medium.
- **Impact:** Approving a trade based on a misread (wrong direction, wrong
  lot, wrong SL/TP).
- **Detectability:** Medium — a human review of the approval screens; weekly
  cross-check vs journal.
- **Recovery:** If a clear mis-approval occurred, close as demo risk-reduction;
  record and annotate.
- **Preventive controls:** Clear summary fields; per-trade risk% displayed;
  confirmation step; approval policy caps.

## 9. Journal corruption scenarios
- **Likelihood:** Low.
- **Impact:** Loss of evidence; inability to reconstruct the record.
- **Detectability:** Low–Medium — report tool fails or metrics look stale
  (e.g. missing rows).
- **Recovery:** Restore from last good backup; reconcile; record the incident;
  verify transaction integrity (positions/trades consistent).
- **Preventive controls:** Transactional writes (implemented); read-only
  reporting; periodic backup; integrity checks during weekly review.

---

## Summary matrix

| Mode | Likelihood | Impact | Detectability |
|---|---|---|---|
| Accidental approval | M | M | High |
| Approval fatigue | M–H | M | M |
| Duplicate approval | L–M | L | High |
| Incorrect account | L | High | High |
| Logging failure | L | M | M |
| Missed notification | M | M | M |
| Restart mistake | M | M | High |
| Incorrect interpretation | M | M | M |
| Journal corruption | L | High | L–M |

---
_Analysis only. No implementation changes._
