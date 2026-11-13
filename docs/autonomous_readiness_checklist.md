# HedgeFund — Autonomous-Trading Readiness Checklist

**Owner:** Hermes orchestrator · **Updated:** 2026-11-12 (Stage 9 wiring fix shipped)
**Status:** DEMO/VALIDATION ONLY. Live capital remains gated behind explicit founder approval.

## 1. What is complete ✅
| Item | Evidence |
|---|---|
| Scanner evaluates all 16 symbols every M15 close | journal scan_results / scan_symbols |
| 5-block confluence candidate generation | signals rows, EURUSD + AUDUSD candidates observed |
| Risk engine + pre-check (volume cap, spread gate, per-symbol caps, geometry) | risk_decisions rows |
| PENDING signal written to journal | signals.status='PENDING' |
| **Telegram approval prompt wiring** (NEW) | scan_cycle → send_approval_message; E2E `SIGNAL_SENT_TO_TELEGRAM` |
| Telegram bot init + send fixed (2 latent bugs) | `_bot` assignment; async send_message |
| YES/NO handling → APPROVE_SIGNAL/REJECT_SIGNAL commands | command journal |
| DemoExecutionBoundary, fingerprint, approve_first, human-in-the-loop | Stage 6/7 verified |
| Stage 9 ops dashboard (read-only) | 8503 |
| 6-bot team + group all on Mercury-3 | verified WORKING |

## 2. What is still blocking fully AUTONOMOUS trading 🔒
Autonomy in the strict sense (no human) is **by design blocked** until validation evidence is collected. Per the charter, the correct target is *approved* demo trading and *then* a funded go/no-go.

| # | Blocker | Risk | Effort | Notes |
|---|---|---|---|---|
| G-1 | **Live-capital authorization** | HIGH (regulatory/financial) | n/a (decision) | Only founder can approve; requires validation evidence first |
| G-2 | **Validation evidence: 50/100/200 approved demo trades** | MEDIUM | weeks (market-dependent) | ~7.5 candidates/day projected; approval flow now live |
| G-3 | **Telegram approval round-trip proven on a REAL new candidate** (as opposed to the E2E send test) | LOW | in progress | send path proven; poll thread + sync handlers + restart recovery all fixed (16b41d0, 2121622); awaiting a fresh 5/5 candidate to execute |
| G-4 | **MT5 execution path in demo** | LOW | DONE — demo connector wired & armed | candidate → fingerprint-bound pending trade → Telegram YES/NO via connector → LiveExecutor.submit (demo boundary); auto-execute-of-held gated (cap 10/day) |
| G-5 | Host → VPS migration | LOW | 1–2 days after purchase | **Not needed yet** — see §4 |
| G-6 | Dashboard 8502 stale duplicate cleanup | LOW | done (user killed) | only 8503 remains — one dashboard |
| G-7 | AC-9 worker-identity tests only run under restricted SID | LOW | 0 (environmental) | pre-existing; not a trading blocker |
| G-8 | Brain-module tests failing (pre-existing dirty worktree) | LOW | need cleanup | unrelated to trading path |

## 3. Next highest-priority blocker
**G-3**: get the *first real* candidate through the whole chain — Telegram prompt → your YES → demo execution → journal row. The send path is now verified; this is the natural next proof, and it needs only time (the next 5/5 candidate) + your thumb on the YES.

## 4. VPS go/no-go guidance
- **Do NOT move to VPS yet.** Current host setup is the right place for the trading engine (MT5 integration, low latency, already-validated).
- **VPS deployment becomes beneficial/justified when:** (a) the demo validation program is running steadily and (b) you want 24/7 uptime for the bot fleet, dashboards, and monitoring independent of this machine — **not** before the engine is validated.
- Recommended order: complete validation → decide funding → then move the *support* stack (observability, dashboard, cron, other bots) to VPS, keeping MT5/Hermes core on host.

## 5. Verification evidence (wiring fix)
- Tests: `test_scan_cycle_telegram_wiring.py` (2 pass), telegram_service suite (29 pass), related scan/approval suites (80 pass overall).
- Full engine suite: 1399 passed / 11 pre-existing unrelated failures (brain module + SID-identity tests).
- E2E: journal event `SIGNAL_SENT_TO_TELEGRAM` (19:36 UTC) after real send to Binod_stark_bot.
