# MM Company — Environment Inventory

**Source:** Kilo host scan + Hermes session data · **Phase 1** · 2026-11-12
All findings tagged VERIFIED / INFERRED / UNKNOWN. Read-only; no secrets.

## Processes (top consumers, VERIFIED)
| PID | Process | Notes |
|---|---|---|
| 41736 | python | 909 MB, high CPU (HedgeFund engine family) |
| 22664 | python | streamlit dashboard **port 8502** (pre-restart instance) |
| 63264 | python | streamlit **port 8503** (current dashboard) |
| 43204 | python | inception proxy port 8000 |
| 69508 | node | port 20128 (snehal-ai gateway) |
| 972 / 58696 | kilo | Kilo agent (port 4096) |
| 2288 / 66908 | vmmem / WSL | 4 GB + 2 GB (WSL2) |

## Listening ports (VERIFIED)
| Port | PID | Service |
|---|---|---|
| 8000 | 43204 | inception proxy |
| 8502 | 22664 | streamlit (old dashboard) |
| 8503 | 63264 | streamlit (current Stage9 ops dashboard) |
| 20128 | 69508 | node / snehal-ai LLM gateway |
| 11434 | 18436 | ollama |
| 4096 | 58696 | kilo agent (localhost) |
| 5432/5433/6379/6380 | Docker | postgres ×2, redis ×2 (Docker Desktop) |
| 3000/3001/4000/5000 | node | various node services |

## Git repos
| Path | Branch |
|---|---|
| `E:\HedgeFund_Binod_v2` | `stage91-operational-readiness` |
| `E:\HFResearchIPCVerify` | not a repo |
| `E:\HedgeFund_Brain` | not a repo |

## Scheduled tasks (custom HF family)
HFWorkerAC3, HFWorkerIPCNeg(+Diag), HFWorkerIPCPos2/3(+Diag), HFWorkerIPCPositive(+2). Rest are OS/vendor (Adobe, HP, McAfee, OneDrive, Google, MS Edge).

## Startup items
- `Ollama.lnk` (Startup folder)

## WSL / Docker
- WSL2 Ubuntu: Running · Docker Desktop running, engine 29.7.2

## .env / config files (names only)
`E:\HedgeFund_Binod_v2\.env(.example)`, `E:\HFResearchIPCVerify\.env.example`, `E:\HedgeFund_Brain\.env(.example)`, `C:\Users\Binod\.hermes\.env`, `C:\Users\Binod\.omniroute\.env`, `E:\HedgeFund_Binod_v2\.secrets.baseline`

## Capability / inventory summary lists
- **What exists:** Hermes + 6 bot profiles; Kilo (host CLI); streamlit dashboards (8502, 8503); engine suite on E:\; Docker Desktop (Postgres/Redis); WSL2 Ubuntu; Ollama; inception proxy (8000); snehal-ai gateway (20128); node services.
- **What is active:** engine (PID 41736 family, LIVE demo), dashboard 8503, Kilo (4096), ollama, Docker, inception proxy, snehal-ai.
- **What is idle:** dashboard 8502 (stale, superseded by 8503); several HFWorker scheduled tasks (on-demand); most node services not confirmed in use.
- **What is redundant:** 8502 vs 8503 dashboards; HFWorker task duplicates (IPCNeg/IPCPos2/3/Positive variants); Docker Postgres/Redis double instances.
