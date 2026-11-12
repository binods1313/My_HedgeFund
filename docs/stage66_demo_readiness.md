# Stage 6.6 — Demo Readiness

**Branch:** `remediation/stage66-hardening` (from `179e427`)
**Date:** 2026-11-12 · **Status:** classification from implemented-branch evidence — no execution.

Stage 6.6 implements/verifies 8 hardening fixes (see `stage66_fix_verification.md`).
This document classifies each demo mode against the **implemented** branch state.

## The evidence set (implemented + verified on this branch)

| Fix | What it guarantees | Blocks which modes |
|---|---|---|
| Stop geometry (F2) | No wrong-side/equal stop can be submitted | all submitted modes |
| Spread gate (F4) | Approval path sees live spread; wide spread blocks; fail-closed | approve-first, supervised, auto |
| Per-symbol cap (F3) | No symbol can concentrate open trades beyond limit | all |
| Real account-state inputs (F1/F5) | Approval grounded in real broker account/specs — not placeholders | approve-first, supervised, auto |
| OrderFingerprint | Approval binds to the exact order; any change invalidates | approve-first, supervised, auto |
| DemoExecutionBoundary (F7) | Only matching DEMO account can receive orders; real/contest denied | approve-first, supervised, auto |
| Transaction-safe journal (F6) | Position+trade+event writes are atomic; no orphaned rows | all (audit integrity) |
| Risk-config propagation (F10) | Configured limits actually apply on the approval path | all |

## Classifications

### Manual MT5 demo — GO
Human reviews, approves, and clicks submit in the terminal. No automation risk.
Verified: demo account (trade_mode=0, 1:100, $100k), PaperExecutor + manual
approval path, Stage5 candidates, boundary + fingerprint enforce the demo
account and exact order. Manual path is unaffected by any residual.

### Approve-first demo — CONDITIONAL GO
All 8 hardening items above are **implemented and verified** on this branch
(105 fix tests pass; 0/8 reproduction findings remain). The two documented
residuals remain, and neither is a new blocker:
1. **MT5-switch atomicity** — boundary check + dispatch are not one atomic MT5
   call; mitigated by double-enforcement (executor + gateway immediately before
   `order_send`). Requires post-dispatch reconciliation or explicit demo-only
   acceptance before GO.
2. **Gateway-free PAPER entry-point wiring** — separate workstream
   (`engine/__main__.py` pre-existing dirty file); does not block the live/demo
   path.

### Supervised demo — CONDITIONAL GO
Same bar as approve-first **plus**: live monitoring, emergency-stop reach, a
human in the loop at the executor level, and a bounded demo record. The engine
state gating (EMERGENCY_STOP/PAUSED) plus the DemoExecutionBoundary are
implemented; the operational monitoring/runbook side remains to be exercised in
a supervised session.

### Auto demo — NO GO
Auto (no human approval) requires calibrated confidence (currently uncalibrated),
the full remediation set, a sustained forward demo record, and a kill-switch
review. None are complete. Hardening does not lift this.

## Summary matrix

| Mode | Classification | Blocking residual |
|---|---|---|
| Manual MT5 demo | **GO** | none |
| Approve-first demo | **CONDITIONAL GO** | MT5-switch atomicity acceptance; gateway-free PAPER wiring |
| Supervised demo | **CONDITIONAL GO** | same + monitoring/runbook exercise |
| Auto demo | **NO GO** | calibration, forward record, kill-switch review |

## Scope guard
No merge; no MT5 connection; no orders; no execution; no signal/strategy/
candidate/confidence changes; no optimization. Verification only.
