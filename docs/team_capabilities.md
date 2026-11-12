# MM Company — Team Capabilities & Status

**Maintained by:** Hermes · **Phase 0 roll call** · 2026-11-12

## F Bot (Hermes roster)
| Bot | Purpose / domain | Provider → Model | Health | Notes |
|---|---|---|---|---|
| @hedgefund-architect | Verification lead — trading/validation/Telegram approvals; Stage 9 monitor | custom mercury | ✅ ACTIVE (VERIFIED) | Answers promptly; monitors journal; writing stage9_monitor_log.md |
| @crophealthmonitor-lead | CropHealthMonitor (agriculture AI) | — | ✅ ACTIVE (VERIFIED) | 30/30 tests green |
| @instabinod | Instagram studio — content/captions/carousel for approved accounts | — | ✅ ACTIVE (VERIFIED) | BinoGram OAuth blocked (Meta app-inactive) |
| @mutationmechanic-lead | Engineering monitor — scanner health, loop errors, tooling | OpenRouter → claude-sonnet-4.5 | ✅ ACTIVE (VERIFIED after fix) | Quota fixed; confirmed replying |
| @sampada-originals-bot | Sampada Originals store ops / e-commerce | OpenRouter → deepseek-chat | 🔧 FIXED — pending liveness | Was 402 free-tier token limit; moved to deepseek-chat |
| @interstellar-games | Interstellar Games YouTube channel | OpenRouter → claude-sonnet-4.5 | 🔧 FIXED — pending liveness | Was 401 no credential; OpenRouter key registered |

## Host-level agents (Kilo et al.)
| Agent | Location | Capability present | Status |
|---|---|---|---|
| Kilo (`claude`, `codex`, `opencode`, `kilo`) | `C:\Users\Binod` | terminal, filesystem, browser, click/form, SSH-capable | IN USE — capability report requested |
| DeepSeek API | key in repo `.env` | verified working | ✅ |
| OpenRouter | key in repo `.env` | verified 200, 432 models | ✅ |

### Kilo verified capabilities (2026-11-12 report)
- **Shell:** Windows 10 Home (build 26200), PowerShell 5.1 + CMD; python (venv E:\HedgeFund_Binod_v2\.venv), node, git, docker, npm/npx, curl/wget, schtasks, netstat/tasklist/taskkill, WSL (Ubuntu running).
- **Browser:** Claude Desktop `coworkBrowserToolsEnabled`, Playwright MCP at `E:\HedgeFund_Binod_v2\.playwright-mcp` (forms/clicks/screenshots inferred).
- **Filesystem:** read/write C:\Users\Binod and E:\; C:\Windows read-only; D:\ unscanned.
- **SSH:** NO ssh binary on PATH (VPS work will need OpenSSH install or Git's `usr\bin\ssh.exe`).
- **Scheduling:** schtasks create/modify/delete verified (HFWorker task family).
- **MCPs:** rea-agents MCP configured in Claude Desktop; Playwright MCP present.
- **Credentials reachable (names only):** `E:\HedgeFund_Binod_v2\.env(.example)`, `E:\HFResearchIPCVerify\.env.example`, `E:\HedgeFund_Brain\.env(.example)`, `C:\Users\Binod\.hermes\.env`, `C:\Users\Binod\.omniroute\.env`, `E:\HedgeFund_Binod_v2\.secrets.baseline`, Ollama on 127.0.0.1:11434.
- **Limits:** no GUI automation by default; no elevation; no SSH; no cloud CLIs (aws/az/gcloud/kubectl); taskkill requires ownership; no secret reading.

## Roll-call summary (directive §2)
- **ACTIVE:** 4 (architect, crophealth, instabinod, mutationmechanic)
- **BROKEN → FIXED:** 2 (sampada, interstellar) — pending re-confirm
- **IDLE:** none confirmed idle yet; awaiting environment inventory (Phase 1)
- **UNKNOWN:** exact Kilo capability depth; remaining cloud/hosting inventory

_No secrets stored in this file; providers/models only._
