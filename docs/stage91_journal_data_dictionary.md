# Stage 9.1 — Journal Data Dictionary

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** documentation — evidence lineage.

Every journal dataset, its purpose, fields, relationships, source, reporting
consumers, expected retention, and audit importance.

---

## 1. `trades`
- **Purpose:** One row per order/trade (open and closed).
- **Fields:** id, ticket (UNIQUE), symbol, side, volume, entry_price, exit_price,
  sl, tp, status (OPEN/CLOSED), magic, broker (MT5/PAPER), ts (open),
  updated_at, paper_realized_pnl.
- **Relationships:** ticket ↔ `positions.ticket`; events reference ticket via
  context_json; risk_decisions reference trade_id.
- **Source:** Executor submit/close (paper + demo).
- **Consumers:** performance report, weekly reviews, dashboard, auditor.
- **Retention:** Full program duration + audit archive.
- **Audit importance:** HIGH — core performance evidence.

## 2. `positions`
- **Purpose:** Current open positions.
- **Fields:** ticket (PK), symbol, side, volume, price_open, price_current, sl,
  tp, profit, magic, updated_at.
- **Relationships:** ticket ↔ `trades.ticket`.
- **Source:** Executor upsert/delete on submit/close.
- **Consumers:** risk engine (account_state), dashboard, reports.
- **Retention:** Program + archive.
- **Audit importance:** HIGH — consistency check vs trades.

## 3. `events`
- **Purpose:** Append-only audit/event log (categories: trade, risk, telegram,
  connector, anomaly, incident, finding, lifecycle).
- **Fields:** id, ts, category, severity, source, message, context_json.
- **Relationships:** context_json references ticket/decision_id/trade_id.
- **Source:** Engine components.
- **Consumers:** reports, incident/audit review, anomaly tracking.
- **Retention:** Full program + archive.
- **Audit importance:** HIGH — the primary evidence trail.

## 4. `risk_decisions`
- **Purpose:** Every risk decision (approve/reject), with reasons and
  fingerprint.
- **Fields:** id, trade_id, symbol, approved, reasons_json, ts,
  order_fingerprint.
- **Relationships:** id ↔ human approval tokens; fingerprint ↔ order.
- **Source:** RiskEngine.evaluate/record.
- **Consumers:** approval flow, auditor, risk review.
- **Retention:** Full program + archive.
- **Audit importance:** HIGH — proves approval grounding.

## 5. `equity_snapshots`
- **Purpose:** Equity/balance over time → drawdown.
- **Fields:** id, equity, balance, margin, open_risk, open_positions, ts,
  paper_only.
- **Relationships:** ts-based; per trading day.
- **Source:** EquityTracker/PaperAccount.observe.
- **Consumers:** performance report (drawdown), dashboard.
- **Retention:** Program + archive.
- **Audit importance:** MEDIUM-HIGH.

## 6. `paper_equity_baselines` / `paper_account`
- **Purpose:** Start-of-day / peak equity baselines; offline paper starting
  balance.
- **Fields:** trading_day, start_of_day_equity, peak_equity; id,
  starting_balance.
- **Source:** PaperAccount.
- **Consumers:** risk engine baselines.
- **Retention:** Program.
- **Audit importance:** MEDIUM.

## 7. `signals`
- **Purpose:** Research/candidate signals (forward scorer).
- **Fields:** id, symbol, direction, entry_price, stop_loss, take_profit,
  bar_ts, ts, score, confidence, is_test, …
- **Source:** Stage5/scan cycle.
- **Consumers:** forward_test_scorer, candidate funnel.
- **Retention:** Program.
- **Audit importance:** MEDIUM — candidate funnel evidence.

## 8. `quotes`
- **Purpose:** Quote/spread snapshots.
- **Fields:** symbol, bid, ask, spread, tick_time, …
- **Source:** Gateway.
- **Consumers:** spread cost analysis (future).
- **Retention:** Program.
- **Audit importance:** MEDIUM (supports spread claims).

## 9. `heartbeats`
- **Purpose:** Engine/gateway liveness.
- **Fields:** id, state, pid, connected, ts.
- **Source:** Engine.
- **Consumers:** ops, incident review.
- **Retention:** Program.
- **Audit importance:** LOW-MEDIUM.

---

## Evidence lineage map

```
Stage5 candidate → signals
  → RiskEngine.evaluate → risk_decisions
  → Approval queue (PendingTrade) → approval events
  → DemoExecutionBoundary → boundary events
  → Executor.submit → trades + positions + events (transactional)
  → EquityTracker → equity_snapshots
  → Reports (demo_performance_report / weekly docs) → audit archive
```

Everything downstream is derived from the tables above; reporting tools are
read-only at the SQLite level.

---
_Data dictionary. No code changes._
