# Stage 9 — Automated Candidate Monitor

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** monitoring/reporting only.

## What it is
An observational, read-only monitor. It does **not** alter strategy behavior,
create approval requests, or execute anything. It reports near-misses (≥3/5
confluence) from data the engine already journals.

## Data source
Every scan evaluation already writes a journal event carrying the full per-block
verdict (`liquidity sweep`, `fair value gap`, `fibonacci OTE`, `ema ribbon`,
`vwap` — each with `agrees` and `detail`). Example:

```
msg: XAUAUD: evaluate decision=NONE agree=1 disagree=4
ctx.blocks: [ {name:"liquidity sweep", agrees:false, detail:"..."}, ... ]
```

So the monitor needs no engine change: it reads these events.

## Tool
`scripts/near_miss_report.py --db <journal> --min-agree 3`

Output per near-miss: **symbol, decision, agreement, failed component(s), UTC
timestamp**. It also aggregates the top failed components and per-symbol
breakdown.

## What it reports
For each 4/5 (and 3/5) near-miss:

- symbol
- direction (NONE for near-misses)
- confluence agreement count
- failed component(s)
- timestamp

No approval request, no execution, no strategy change.

## Run cadence (suggested)
- After each trading day: run the tool, append excerpt to weekly report.
- Logged automatically in the journal already; the tool just makes it readable.

## Guarantees
- `PRAGMA query_only`-style read intent; opens journal read-only.
- No writes, no state change, no signal path modification.

_Monitoring only. No strategy/engine changes._
