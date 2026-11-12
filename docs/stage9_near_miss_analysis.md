# Stage 9 — Near-Miss Analysis

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** evidence — no recommendations.

Source: session journal evaluate events (125 evaluations, 44 near-misses with
≥3/5 confluence agreement). Tool: `scripts/near_miss_report.py` (read-only).

## Most common missing confluence component

| Rank | Component | Near-miss failures |
|---|---|---|
| 1 | **fibonacci OTE** | 41 |
| 2 | ema ribbon | 8 |
| 3 | vwap | 3 |

The **fibonacci OTE** block is the dominant blocker: it is the failed component
in 41 of 52 near-miss failure instances (and in nearly every 4/5 case).

## Near-miss detail (sample, all agree≥3)

| Timestamp (UTC) | Symbol | Agreement | Failed component(s) |
|---|---|---|---|
| 13:13:19 | EURUSD | 3/5 | fibonacci OTE, ema ribbon |
| 13:13:19 | GBPUSD | 4/5 | fibonacci OTE |
| 13:13:19 | USDCAD | 3/5 | fibonacci OTE, ema ribbon |
| 13:13:20 | NZDUSD | 3/5 | ema ribbon, vwap |
| 13:13:20 | EURGBP | 4/5 | ema ribbon |
| 13:13:20 | GBPJPY | 4/5 | fibonacci OTE |
| 13:13:20 | CHFJPY | 4/5 | fibonacci OTE |
| 13:13:20 | XAGUSD | 4/5 | fibonacci OTE |
| 13:14:20 | AUDUSD | 4/5 | fibonacci OTE |
| 13:14:20 | NZDUSD | 3/5 | fibonacci OTE, ema ribbon |
| 13:14:20 | AUDJPY | 4/5 | fibonacci OTE |
| 13:15:21 | USDJPY | 3/5 | fibonacci OTE, ema ribbon |
| 13:30:22 | EURUSD | 4/5 | fibonacci OTE |
| 13:30:22 | NZDUSD | 4/5 | fibonacci OTE |
| 13:30:23 | EURJPY | 3/5 | fibonacci OTE, vwap |
| 14:53:20 | EURUSD | 3/5 | fibonacci OTE, ema ribbon |
| 14:54:20 | AUDUSD | 4/5 | fibonacci OTE |
| 15:00:21 | EURUSD | 4/5 | fibonacci OTE |
| 15:00:21 | NZDUSD | 4/5 | fibonacci OTE |
| 15:09:11 | EURUSD | 4/5 | fibonacci OTE |

Full per-symbol component table:
| Symbol | Failed components (count) |
|---|---|
| AUDJPY | fibonacci OTE:3 |
| AUDUSD | fibonacci OTE:5 |
| CHFJPY | fibonacci OTE:1 |
| EURGBP | fibonacci OTE:5, ema ribbon:1, vwap:1 |
| EURJPY | fibonacci OTE:1, vwap:1 |
| EURUSD | fibonacci OTE:6, ema ribbon:2 |
| GBPJPY | fibonacci OTE:2 |
| GBPUSD | fibonacci OTE:1 |
| NZDUSD | fibonacci OTE:7, ema ribbon:2, vwap:1 |
| USDCAD | fibonacci OTE:2, ema ribbon:2 |

## Behavior summary
- The strategy is blocked most often by **fibonacci OTE** (price not inside the
  0.618–0.786 retracement band at evaluation time). This is a market-structure
  condition, frequent across symbols — not a single-symbol quirk.
- **ema ribbon** is the second-most-common blocker (trend stack not aligned /
  sloping against the setup).
- **vwap** rarely blocks (price usually on the right side of session VWAP).

## Scope
Observation only. **No change is recommended** to confluence rules, thresholds,
or components.

_Evidence only. No strategy changes._
