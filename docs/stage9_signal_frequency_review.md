# Stage 9 — Signal Frequency Review

**Branch:** `stage91-operational-readiness` · **Date:** 2026-11-12 · **Status:** evidence review — no logic changes.

Session window analyzed: **2026-11-12 ~12:35–15:12 UTC** (demo engine live on
`config_demo.yaml`, 16 symbols). All numbers are from the session journal
(`data/engine_demo_validation.db`).

---

## 1. Candidate frequency

| Metric | Value |
|---|---|
| Scan cycles (IDLE → SCANNING) | **47** in window |
| M15 closed-bar evaluations | **125** (per-symbol ≈8 × 16 symbols) |
| Actual candidates generated | **1** (EURUSD SELL, 13:15 UTC) |
| Candidates per hour (window) | ≈0.38 |
| Candidates per day (extrapolated) | ≈9 (if cadence held 24h) — **not** established, small sample |
| Expected time between candidates | ≈2.6 h at current observed rate |

**Answer: "Is one candidate in several hours abnormal or expected?"**
**Expected**, given the strategy's full-confluence requirement. Of 125
evaluations, only **1 (0.8%)** reached 5/5 confluence agreement. The
frequencies (47 scans → 125 bar evaluations → 1 candidate) are consistent with
a strict multi-factor gate, not with a broken scanner. A candidate every ~2–4
hours is the normal operating regime of this confluence strategy on M15
across 16 symbols **when the market is not producing extreme confluence**; it
is not evidence of a fault.

---

## 2. Per-symbol evaluation verification (current session)

| Symbol | Evaluations | NONE | BUY | SELL | agree=0 | a1 | a2 | a3 | a4 | a5 |
|---|---|---|---|---|---|---|---|---|---|---|
| EURUSD | 7 | 6 | 0 | **1** | 0 | 0 | 0 | 2 | 4 | 1 |
| GBPUSD | 8 | 8 | 0 | 0 | 0 | 7 | 0 | 0 | 1 | 0 |
| USDJPY | 8 | 8 | 0 | 0 | 0 | 4 | 3 | 1 | 0 | 0 |
| USDCAD | 8 | 8 | 0 | 0 | 0 | 4 | 2 | 2 | 0 | 0 |
| USDCHF | 7 | 7 | 0 | 0 | 0 | 5 | 2 | 0 | 0 | 0 |
| AUDUSD | 8 | 8 | 0 | 0 | 0 | 2 | 1 | 0 | 5 | 0 |
| NZDUSD | 8 | 8 | 0 | 0 | 0 | 0 | 0 | 2 | 6 | 0 |
| EURGBP | 8 | 8 | 0 | 0 | 0 | 0 | 2 | 1 | 5 | 0 |
| EURJPY | 8 | 8 | 0 | 0 | 0 | 5 | 2 | 1 | 0 | 0 |
| GBPJPY | 8 | 8 | 0 | 0 | 0 | 5 | 1 | 0 | 2 | 0 |
| AUDJPY | 8 | 8 | 0 | 0 | 0 | 3 | 2 | 0 | 3 | 0 |
| CHFJPY | 8 | 8 | 0 | 0 | 0 | 6 | 1 | 0 | 1 | 0 |
| XAUUSD | 7 | 7 | 0 | 0 | 0 | 7 | 0 | 0 | 0 | 0 |
| XAGUSD | 8 | 8 | 0 | 0 | 0 | 6 | 1 | 0 | 1 | 0 |
| XAUEUR | 8 | 8 | 0 | 0 | 0 | 5 | 0 | 0 | 3 | 0 |
| XAUAUD | 8 | 8 | 0 | 0 | 0 | 5 | 0 | 0 | 3 | 0 |
| **Total** | **125** | **124** | 0 | **1** | 0 | 64 | 17 | 9 | 34 | 1 |

**Verification result:** all 16 tradable symbols were scanned and evaluated;
no symbol is being skipped. Only EURUSD produced a signal (SELL), and only
once. Synthesis: the scanner is evaluating the full universe.

---

## 3. Candidate suppression report (last 24h → session window)

| Stage | Count | % of evaluations |
|---|---|---|
| Evaluations (bars evaluated) | 125 | 100% |
| Reached partial confluence (≥3 rules agree) | 44 | 35.2% |
| — missed by exactly **1** rule (agree=4) | 34 | 27.2% |
| — missed by exactly **2** rules (agree=3) | 9 | 7.2% |
| Became actual candidates (agree=5) | **1** | 0.8% |

**Interpretation:** the strategy is **strictly selective** — it requires all 5
confluence blocks to agree. 35% of evaluations came within 1–2 rules of a
signal (27% within one rule). This is a **design property** of the frozen
strategy, not a malfunction. **No logic change is proposed.** The market was
not "quiet" in a way that starved the scanner (47 scans, 125 evaluations, 44
near-misses); rather, the bar for a candidate is high.

---

## 4. Monitoring and next-candidate reporting

Continue monitoring. On the next valid candidate, we will report before any
execution:

- symbol / direction
- confidence / score
- confluence components (each block's agrees + detail)
- calculated lot size (with new cap)
- risk % (entry-to-stop per equity)
- the full approval payload (what would be sent to Telegram)

No optimization, no forced trades, no weakening of standards.

---

## Evidence note
All numbers are journal-derived. Only **1 risk decision** exists (EURUSD,
approved=1 at 13:15 — the candidate that was then pre-check-rejected by the
*old* 0.1-lot cap; the cap is now 1.0 lot). Post-cap restart (15:05) has not
yet produced a new full-confluence candidate.

_Review only. No code/strategy changes._
