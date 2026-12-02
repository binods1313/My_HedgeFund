#!/usr/bin/env python
"""Read-only milestone tracker for the demo validation program.

Reports each bot's demo balance/equity and progress toward the $160k
validation target. Pure read-only: opens the engine DB with mode=ro,
reads Vector's dashboard API, and (when the cached HF snapshot is stale)
re-probes HF's live account via MT5 under the HEdgeFundBot credential.

Never writes to the engine DB or orders anything.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import sys
import urllib.request

HF_DB = pathlib.Path(r"E:\HedgeFund_Binod_v2\data\engine_demo_validation.db")
VECTOR_API = "http://127.0.0.1:8765/api/state"
HF_SNAPSHOT = pathlib.Path(r"C:\ProgramData\HFProbe\hf_account.json")
HF_PROBE_PY = pathlib.Path(r"C:\ProgramData\HFProbe\hf_account_probe.py")
BOT_CRED = pathlib.Path(r"E:\HedgeFund_Binod_v2\scripts\bot_cred.enc")
VENV_PY = r"E:\HedgeFund_Binod_v2\.venv\Scripts\python.exe"
PS1_RUNNER = pathlib.Path(r"C:\Users\Binod\AppData\Local\hermes\cache\scratch\hf_account_as_bot.ps1")

TARGET_EQUITY = 160_000.0   # per-account demo equity go-live gate
TARGET_COMBINED_PROFIT = 160_000.0   # combined net profit goal
START_PER_ACCOUNT = 100_000.0


def _now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def read_hf_snapshot() -> dict | None:
    if not HF_SNAPSHOT.exists():
        return None
    try:
        data = json.loads(HF_SNAPSHOT.read_text())
    except Exception:
        return None
    mtime = dt.datetime.fromtimestamp(HF_SNAPSHOT.stat().st_mtime, dt.timezone.utc)
    data["_age_s"] = int((_now_utc() - mtime).total_seconds())
    return data


def refresh_hf_snapshot() -> dict | None:
    """Re-probe HF live account (spawns a short subprocess as the bot)."""
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(PS1_RUNNER)],
            capture_output=True, timeout=90, check=False)
    except Exception:
        return None
    return read_hf_snapshot()


def read_vector() -> dict | None:
    try:
        with urllib.request.urlopen(VECTOR_API, timeout=8) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def main() -> int:
    hf = read_hf_snapshot()
    if hf is None or hf.get("_age_s", 9999) > 1800:
        hf = refresh_hf_snapshot()
    vec = read_vector()

    lines: list[str] = []
    lines.append("🎯 *Milestone Tracker — $160k Demo Validation Target*")
    lines.append(f"  as of {_now_utc().strftime('%Y-%m-%d %H:%M UTC')}")
    lines.append("")

    hf_bal = hf_equ = None
    if hf and hf.get("init_ok"):
        hf_bal = float(hf.get("balance") or 0)
        hf_equ = float(hf.get("equity") or 0)
        lines.append(f"  HedgeFund (5057151780): balance=${hf_bal:,.2f}  "
                    f"equity=${hf_equ:,.2f}   positions={hf.get('positions')}")
    else:
        lines.append("  HedgeFund (5057151780): (unavailable)")

    vec_bal = vec_equ = None
    if vec:
        a = vec.get("account") or {}
        vec_bal = float(a.get("balance") or 0)
        vec_equ = float(a.get("equity") or 0)
        lines.append(f"  Vector (116303049):      balance=${vec_bal:,.2f}  "
                    f"equity=${vec_equ:,.2f}   positions={len(vec.get('positions') or [])}")
    else:
        lines.append("  Vector (116303049):      (unavailable)")

    lines.append("")
    known_bal = [b for b in (hf_bal, vec_bal) if b is not None]
    known_equ = [e for e in (hf_equ, vec_equ) if e is not None]
    if known_bal and known_equ:
        total_bal = sum(known_bal)
        total_equ = sum(known_equ)
        total_profit = total_equ - 2 * START_PER_ACCOUNT
        hf_equ_f = float(hf_equ or 0.0)
        vec_equ_f = float(vec_equ or 0.0)
        lines.append(f"  Combined balance: ${total_bal:,.2f} | "
                    f"combined equity: ${total_equ:,.2f} | "
                    f"net profit: ${total_profit:,.2f}")
        lines.append(
            f"  Per-account equity gate $160k: "
            f"HF {100.0 * hf_equ_f / TARGET_EQUITY:.1f}% "
            f"| Vector {100.0 * vec_equ_f / TARGET_EQUITY:.1f}% "
            f"(target 100%)")
        lines.append(
            f"  Combined-profit gate $160k: "
            f"{100.0 * total_profit / TARGET_COMBINED_PROFIT:.1f}% "
            f"(target 100%)")
    else:
        lines.append("  (both accounts not reachable — no totals)")

    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
