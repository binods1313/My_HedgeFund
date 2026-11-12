# Stage 9.1 — Incident Response Playbook

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** playbook.

For each incident: severity, immediate actions, evidence preservation,
escalation path, recovery conditions, post-mortem requirements.

---

## 1. Demo boundary breach
- **Severity:** CRITICAL
- **Immediate:** Stop trading; block further approvals; verify whether any
  order reached a non-demo account.
- **Evidence:** Preserve journal, gateway logs, account_info snapshots, all
  events around the breach.
- **Escalation:** Immediate governance + architect review.
- **Recovery:** Confirm boundary is armed and fingerprint correct; re-run
  dry-run proof; only resume after sign-off.
- **Post-mortem:** Root cause, how it bypassed the boundary, fixes required.

## 2. Fingerprint mismatch
- **Severity:** HIGH
- **Immediate:** Do not submit; record the mismatch; verify the configured
  fingerprint vs the actual account.
- **Evidence:** account_info snapshot, configured fingerprint, event log.
- **Escalation:** Operator → governance.
- **Recovery:** Correct the configured fingerprint only if it was the error;
  otherwise the account is wrong — do not trade.
- **Post-mortem:** Whether config drift or wrong-account selection caused it.

## 3. Journal inconsistency
- **Severity:** HIGH
- **Immediate:** Stop trading; confirm whether positions/trades mismatch
  (orphan rows).
- **Evidence:** Full journal copy; transaction logs.
- **Escalation:** Governance + engineer (read-only investigation).
- **Recovery:** Reconcile from the last consistent state; verify transaction
  integrity before resume.
- **Post-mortem:** Which write path produced the inconsistency; whether the
  transaction boundary held.

## 4. Unknown order fate
- **Severity:** CRITICAL
- **Immediate:** Treat as HALT; assume order may have filled; do not retry; do
  not assume a fill.
- **Evidence:** gateway resolution, order payload, journal around the send.
- **Escalation:** Immediate governance + architect.
- **Recovery:** Reconcile with the broker (positions query) before any further
  action.
- **Post-mortem:** Terminal/broker behavior, timeout, resolution logic.

## 5. Emergency stop
- **Severity:** HIGH
- **Immediate:** Confirm engine is in EMERGENCY_STOP; block new approvals; close
  risk-reducing positions if appropriate.
- **Evidence:** halt event, reason, equity snapshot.
- **Escalation:** Operator record → weekly review (or immediate if drawdown ≥6%).
- **Recovery:** Clear only after cause understood; re-run dry-run; resume from
  IDLE.
- **Post-mortem:** Triggering condition, action taken, recovery narrative.

## 6. MT5 disconnect
- **Severity:** MEDIUM
- **Immediate:** Note gateway status; stop approvals requiring live quotes;
  verify no half-sent order.
- **Evidence:** gateway heartbeats, errors, last success timestamps.
- **Escalation:** Operator → weekly review if persistent.
- **Recovery:** Reconnect per gateway procedure; verify account + boundary
  again; resume.
- **Post-mortem:** Disconnect cause, duration, impact.

## 7. Broker rejection
- **Severity:** MEDIUM
- **Immediate:** Record rejection reason/retcode; do not blindly retry.
- **Evidence:** order payload, rejected result, retcode.
- **Escalation:** Operator → weekly review if repeated.
- **Recovery:** Understand why (invalid price, wrong lot, market closed);
  re-approve only with a fresh, valid request.
- **Post-mortem:** Rejection pattern, whether policy caps caused it.

## 8. Stale approval execution
- **Severity:** HIGH
- **Immediate:** The system refuses stale approvals (fingerprint change); if
  any stale approval executed, flag immediately.
- **Evidence:** approval token, decision id, fingerprint comparison.
- **Escalation:** Governance.
- **Recovery:** Require fresh approval; verify the executed trade is valid.
- **Post-mortem:** How staleness occurred; whether the fingerprint gate held.

## 9. Duplicate ticket detection
- **Severity:** MEDIUM
- **Immediate:** Verify the duplicate ticket did not create a second position;
  confirm single-use token blocked the second send.
- **Evidence:** tickets, positions, events, token consumption.
- **Escalation:** Operator → weekly review.
- **Recovery:** If two positions exist, close one as risk-reduction; reconcile
  journal.
- **Post-mortem:** Whether duplicate arose from a retry bug or an operator
  double-approval.

---

## General principles
- Any CRITICAL incident stops trading until sign-off.
- All incidents produce a preserved evidence bundle and a written record.
- Recovery always includes re-running the Stage 7 dry-run proof before resuming.

---
_Playbook. No code changes._
