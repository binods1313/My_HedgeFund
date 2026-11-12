# Stage 9.1 — Executive Validation Dashboard Spec

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** spec — documentation only.

## Purpose

One dashboard surface with four views feeding from the journal (read-only).
No new data is required beyond what the journal already holds.

## Shared metrics

Trade Count · Approval Rate · Win Rate · Profit Factor · Expectancy · Gross
Profit · Gross Loss · Drawdown · Open Risk · Open Positions · Symbol Exposure ·
Emergency Stops · Policy Violations.

---

## Views

### 1. Executive view
- **Wireframe:** single-page KPI band.
  - Top row: trade count, approval rate, win rate (with interval), profit
    factor, expectancy, max drawdown.
  - Second row: gross profit, gross loss, net, open positions, open risk.
  - Trend sparklines for equity, weekly win rate, weekly net.
- **Purpose:** at-a-glance program status for governance.

### 2. Risk view
- **Wireframe:**
  - Gauge blocks vs caps: per-trade risk %, aggregate risk %, daily loss,
    weekly loss, drawdown, XAUUSD exposure, open positions, per-symbol counts.
  - Color: green (clear) / amber (near cap) / red (breach/halt).
  - Halt banner when EMERGENCY_STOP.
- **Purpose:** prove risk policy compliance in real time.

### 3. Operator view
- **Wireframe:**
  - Approval queue: pending candidates with symbol/side/entry/SL/TP/lot/risk%
    and Approve/Reject buttons (human-gated).
  - Current positions list with live PnL.
  - Recent events feed (fills, rejects, anomalies).
- **Purpose:** the working console for approve_first operations.

### 4. Auditor view
- **Wireframe:**
  - Evidence completeness panel: journal file, weekly report count, missing
    tables, last audit snapshot.
  - Funnel chart: candidates → approved → executed → closed.
  - Full event log with filters (category/severity/ts).
  - Read-only indicator (query_only).
- **Purpose:** verifiable audit access.

## Dashboard sections (shared layout)

1. Header: program name, branch, mode (demo/approve_first), session ID.
2. KPI band (executive).
3. Risk compliance panel (risk).
4. Positions + approval queue (operator).
5. Evidence + audit panel (auditor).

## Data refresh

Pull from the journal on each load; no write access. All figures derive from
the tables in `stage91_journal_data_dictionary.md`.

---
_Spec only. No code changes._
