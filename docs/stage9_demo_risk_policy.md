# Stage 9 — Demo Validation Risk Policy

**Branch:** `stage9-demo-validation` · **Date:** 2026-11-12 · **Status:** policy — document only, no code changes.

This is the operational risk policy for the forward demo validation program
(Phase 9). It governs **evidence collection only** — no strategy modification,
no optimization, no tuning. All limits below are policy defaults for the demo
session; they are not code changes.

---

## 1. Maximum risk per trade
- Hard cap: **0.5% of demo equity per trade** (entry-to-stop risk).
- Policy default: 1.0% per-trade limit exists in `RiskLimits`; the demo
  session operator adopts **0.5%** as the working cap to preserve runway over
  200 approved trades.
- No trade may be approved if projected risk exceeds this cap.

## 2. Maximum aggregate risk
- Total open risk across all positions ≤ **5% of demo equity** (sum of
  entry-to-stop risk). This is tighter than the engine default (10%) and is a
  session-level policy choice.

## 3. Maximum daily loss
- Daily realized + unrealized loss ≤ **2% of demo equity**. On breach: engine
  halt, no new approvals for the day.

## 4. Maximum weekly loss
- Weekly net loss ≤ **4% of demo equity** (Monday open → Friday close).
  On breach: halt + weekly review before resuming.

## 5. Maximum monthly loss
- Monthly net loss ≤ **8% of demo equity**. On breach: halt + full monthly
  review; session continues only with an explicit governance sign-off.

## 6. Maximum open positions
- **5 open positions** portfolio-wide (matches `max_open_trades` default).
- A new approval is refused if the count is at or above this limit.

## 7. Maximum concurrent positions per symbol
- **2 open positions per symbol** (matches `max_open_trades_per_symbol`
  default). A 3rd concurrent position in any symbol is refused.

## 8. Maximum total XAUUSD exposure
- **1 open XAUUSD position at a time** (see `stage9_symbol_exposure_review.md`
  — XAUUSD is the highest-concentration, highest-op-risk symbol in the set).
- Aggregate XAUUSD risk ≤ 1.5% of equity.

## 9. Correlation limits
- Do **not** hold simultaneous positions in more than **two** symbols from the
  same high-correlation cluster (e.g. EURUSD/GBPUSD/AUDUSD; USDJPY/AUDJPY;
  XAUUSD/XAUEUR/XAUAUD).
- Combined net exposure of any correlated cluster ≤ 4% of equity.

## 10. Exposure concentration limits
- No single symbol may represent > **30%** of open trade count.
- No single symbol may represent > **40%** of total open risk.

## 11. Trade approval requirements
- Every trade requires explicit **human approval** (approve_first). No
  automatic approval, no autonomous execution.
- The operator must review: symbol, side, entry, SL, TP, lot, spread, risk %,
  and per-symbol/per-correlation limits before approving.

## 12. Trade rejection requirements
- Reject if any limit above is breached, or if any of: demo boundary
  (trade_mode != 0 / fingerprint mismatch), wrong-side stop, spread violation,
  per-symbol cap, emergency stop, stale/duplicate approval, or risk-gate
  rejection. Rejections are journaled.

## 13. Emergency stop criteria
- Manual emergency stop is always available to the operator.
- Automatic emergency stop on: daily loss limit breach (2%), a `HALT`
  resolution from the gateway (unknown order fate), engine `EMERGENCY_STOP`
  state, or any unhandled execution anomaly.

## 14. Drawdown halt criteria
- Halt if equity drawdown from session peak exceeds **6%**.
- The halt persists until a human reviews and explicitly clears it; the
  forward record must note the halt.

## 15. Journal requirements
- Every trade, approval, rejection, halt, and event is journaled (positions,
  trades, events, risk_decisions, equity_snapshots).
- Weekly reports are generated from the journal only
  (`scripts/demo_performance_report.py`).

## 16. Restart requirements after trading halt
- After any halt: confirm the cause, verify journal consistency (no orphaned
  rows), re-run the Stage 7 dry-run proof, then resume from `IDLE`.
- Daily-loss halts clear at next trading day; drawdown/manual halts require
  explicit human clear.

## 17. Demo-account-only requirements
- `StudioExecutionBoundary` must be armed (trade_mode == 0, fingerprint match)
  on every submit. Any non-demo account is refused. No live capital is ever
  at risk.

## 18. Human approval requirements
- Human-in-the-loop is mandatory for every trade. No auto mode. One approval
  per trade; duplicate approvals are blocked.

## 19. Escalation procedures
- **Level 1 (operator):** daily-loss breach, drawdown halt, per-symbol cap
  refusal, correlation-cluster refusal — operator records and continues within
  policy.
- **Level 2 (governance):** weekly-loss breach, monthly-loss breach, repeated
  XAUUSD rejections, any execution anomaly — escalate to the validation
  governance review (weekly).
- **Level 3 (halt):** unknown order fate (`HALT`), any incident that touches
  the demo-account boundary, or any suspected control failure — stop trading,
  preserve all journal evidence, and raise an incident record.

## 20. Audit logging requirements
- All policy decisions, approvals, rejections, halts, escalations, and weekly
  reviews are journaled and preserved.
- Evidence preservation: the journal DB is read-only to reporting tools; no
  report tool may write to it.
- Monthly audit evidence bundle is archived (journal + reports + review notes).

---

## Policy scope
No implementation changes. No strategy changes. This policy governs the human
operator during evidence collection only.

_End of Stage 9 risk policy._
