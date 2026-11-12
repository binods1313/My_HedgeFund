# MM Company — Secrets & Risk Findings

**Phase 1** · 2026-11-12 · Read-only audit. No secret values stored here.

## Findings

| # | Finding | Severity | Evidence (tag) |
|---|---|---|---|
| S-001 | `.env` files exist in multiple locations and are read by multiple processes; keys are reachable by any process running as Binod | MEDIUM | Kilo inventory (VERIFIED) |
| S-002 | `E:\HedgeFund_Binod_v2\.secrets.baseline` exists (secrets baseline file) — review whether it stores plaintext or fingerprints | MEDIUM | Kilo inventory (VERIFIED) |
| S-003 | `.env` files are present in git-tracked project dirs; risk of accidental commit if not gitignored | MEDIUM | `E:\HedgeFund_Binod_v2\.env` (VERIFIED) |
| S-004 | OpenAI/Google/Ollama/OpenRouter/Inception API keys all accessible under one user account | MEDIUM | Kilo (VERIFIED) |
| S-005 | Docker Desktop exposes Postgres/Redis on localhost ports (5432/5433/6379/6380) | LOW | Kilo (VERIFIED) |
| S-006 | No SSH client binary on host → VPS provisioning will require Git-for-Windows OpenSSH or installing ssh | LOW | Kilo (VERIFIED) |
| S-007 | WSL2 + Docker both running → large RAM use (vmmem 4 GB + WSL 2 GB), not a security issue | INFO | Kilo (VERIFIED) |

## Actions (proposed, NOT executed — no changes made)
1. Confirm `.gitignore` excludes `.env*` in every repo (E:\HedgeFund_Binod_v2 and E:\HedgeFund_Brain).
2. Review `.secrets.baseline` — ensure it contains fingerprints/hashes, not plaintext credentials.
3. For VPS: install/use SSH (Git for Windows ships `ssh.exe` under `usr\bin` — verify when needed).
4. Flag for founder: rotate any key that may have been committed to a public repo (binods1313 / binus6642-hue mirrors).

_No secrets stored. Provider/model names only._
