# PIT-Safe Research Fixture Library — Collection Results

Target project: `E:\HedgeFund_Binod_v2`
Fixture dir: `E:\HedgeFund_Binod_v2\data\pilot_fixtures_multicurr\`
Schema: FixtureStore record (schema_version 1.0, vintage v1).
Rule: available_at = first-knowable official release time (never backfilled); unverifiable records omitted.
Collection window: Q3 2026 (Jul 1 – Sep 30) unless noted. Collected at UTC: 2026-11-10T07:27:25+00:00.

## Results by job

### JOB 1 — Central-bank decision dates, Q3 2026 (7 records)
| File | Currency | Records | Source | Notes |
|------|----------|---------|--------|-------|
| `news_eur_q3_2026.json` | EUR | 2 | ECB Governing Council | Jul 23 2026 (13:45 CET = 11:45 UTC); Sep 10 2026 (13:45 CET = 11:45 UTC). Decision press release precedes the 14:45 CET press conference. |
| `news_gbp_q3_2026.json` | GBP | 1 | Bank of England MPC | Sep 17 2026 (12:00 BST = 11:00 UTC). **No August 2026 MPC meeting** exists on the official BoE 2026 schedule (Feb/Mar/Apr/Jun/Jul/Sep/Nov/Dec), so no August record was emitted per the omit-if-unverifiable rule. |
| `news_aud_q3_2026.json` | AUD | 2 | RBA Board | Aug 11 2026 (14:30 AEST = 04:30 UTC); Sep 29 2026 (14:30 AEST = 04:30 UTC). |
| `news_jpy_q3_2026.json` | JPY | 2 | Bank of Japan Policy Board | Jul 31 2026 (12:11 JST = 03:11 UTC); Sep 18 2026 (11:54 JST = 02:54 UTC). |

### JOB 2 — FRED/ALFRED CPIAUCSL vintages (4 records)
| File | Records | Source | Notes |
|------|---------|--------|-------|
| `fred_cpi_vintages.json` | 4 | FRED/ALFRED (alfred.stlouisfed.org) | Vintages 2025-10-01, 2026-01-01, 2026-07-01, 2026-11-01. The `fredgraph.csv?vintage_date=` endpoint returned the current (latest) vintage for every date, so ALFRED `alfredgraph.csv` was used, which honors `vintage_date` and returns historically distinct vintages. available_at = vintage date. One empty observation (2025-10-01) encoded as `value: null`. |

### JOB 3 — BLS US high-impact release schedule, Jul–Sep 2026 (9 records)
| File | Records | Source | Notes |
|------|---------|--------|-------|
| `news_usd_bls_q3_2026.json` | 9 | BLS Schedule of Selected Releases 2026 | CPI, Employment Situation, PPI releases at 08:30 AM ET = 12:30 UTC (EDT). Direct `bls.gov` access was blocked by bot protection (403 / Chrome would not launch in this environment); schedule data was read from the official BLS schedule pages (`bls.gov/schedule/2026/0{7,8,9}_sched.htm`) via search-returned official content and corroborated by archived release USDL-26-1291 (8:30 a.m. ET Fri Aug 7 2026). |

### JOB 4 — Licensed historical news archive
| Status | Notes |
|--------|-------|
| Skipped | No licensed archive credentials/legal access available; not attempted, per instructions (no credentials shared, no brokerage logins). |

## Totals
- Records produced: 20 (7 + 4 + 9)
- Records omitted by rule: BoE August 2026 MPC meeting (does not exist on official schedule)
- Files written: 6 under `data\pilot_fixtures_multicurr\`

## PIT / quality notes
- All event_time / available_at converted to UTC ISO8601 with `+00:00`.
- Every record carries `source_urls` and `collected_at_utc` in its meta block.
- No fabricated dates: every event traces to an official central bank / BLS / FRED-ALFRED source.
- Read-only browsing only; no orders, no brokerage accounts, no credentials.
