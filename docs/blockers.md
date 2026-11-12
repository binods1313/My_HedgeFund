# MM Company — Blockers

**Maintained by:** Hermes (orchestrator) · **Date:** 2026-11-12

| # | Blocked task | What I need from founder / Kilo | Status |
|---|---|---|---|
| B-001 | Hostinger KVM 2 VPS (24-month prepaid shown; want 1 month) | Founder: purchase KVM 2 for 1 month using coupon MM-HERMES. **Do NOT finish checkout** — flagged per directive | OPEN |
| B-002 | VPS provisioning (docker-compose, setup.sh prepared, not executed) | Requires server to exist + founder approval; then Kilo runs setup over SSH | WAITING on B-001 |
| B-003 | @mutationmechanic-lead model quota (402/404) | **RESOLVED 2026-11-12**: provider → OpenRouter, model → claude-sonnet-4.5, OpenRouter API key registered; CONFIRMED WORKING (replied). Config backed up | CLOSED |
| B-006 | @sampada-originals-bot OpenRouter free-tier token limit (402: 57462 > 13333 on claude-sonnet-4.5) | **RESOLVED 2026-11-12**: model → deepseek/deepseek-chat (cheaper, higher context), OpenRouter key registered. Pending liveness confirm | CLOSED (verify) |
| B-007 | @interstellar-games no active OpenRouter/anthropic credential (401) | **RESOLVED 2026-11-12**: moved to inception/mercury-3; added `inception` provider entry to its providers map + registered repo-inception key (live HTTP 200). Liveness pending hop-limit reset | CLOSED |
| B-004 | Live trading / real capital | Requires explicit founder written approval through Telegram approval framework. Demo/validation only until then | GATE |
| B-005 | Kilo host/SSH work | Kilo runs from host terminal (`C:\Users\Binod`, CLI `claude`/`codex`/`opencode`/`kilo`). Tasks delegated via direct CLI or task spec | IN USE |

_Log only. No secrets stored._
