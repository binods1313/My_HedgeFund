#!/usr/bin/env python3
"""Time Machine health watchdog (read-only, Telegram alerts only on trouble).

Runs against the live journal with PRAGMA query_only=ON. It NEVER writes to
the DB, never restarts anything, and is silent when healthy. It alerts only
when one of these is true:

  1. >=1 timemachine_error event in the last 24h, OR
     error rate > 20% over the last 10 TM runs.
  2. Silence-failure: >=1 AUTO_EXECUTE_EXECUTED / AUTO_EXECUTE_QUEUED in the
     last 24h but ZERO timemachine_ok events in that window (the TM wiring is
     not logging verdicts while trades are happening).

Cooldown: a state file under cache/scratch records the last alert time; no
second alert is sent within --cooldown-hours (default 12). This prevents spam
while the engine runs every few minutes. Exit code 0 always (never fails the
caller); prints a one-line status.

Usage:
    python -m scripts.tm_health_watchdog --dry-run
    python -m scripts.tm_health_watchdog
Scheduled: every 6h via schtasks or Hermes cron.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO / "data" / "engine_demo_validation.db"
DEFAULT_ENV = REPO / ".env"
# Stable, per-user state location (survives reboots; independent of TMPDIR,
# which MSYS/python may resolve differently). Hermes scratch is pruned.
_STATE_BASE = Path(
    os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
) / "hermes" / "cache" / "scratch"
STATE_FILE = _STATE_BASE / "tm_watchdog_state.json"


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def open_ro(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only=ON")
    return c


def read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        return False
    import urllib.request
    data = json.dumps({"chat_id": int(chat), "text": text,
                        "parse_mode": "MarkdownV2"}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return bool(json.loads(r.read()).get("ok", False))
    except Exception:
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--dry-run", action="store_true", help="print, do not send")
    ap.add_argument("--cooldown-hours", type=float, default=12.0)
    args = ap.parse_args()

    load_env(DEFAULT_ENV)
    c = open_ro(args.db)
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(hours=24)).isoformat()

    # TM runs + errors in last 24h
    err_24 = c.execute(
        "SELECT COUNT(*) FROM events WHERE category='timemachine' "
        "AND context_json LIKE '%timemachine_error%' AND ts >= ?",
        (cutoff,)).fetchone()[0]
    ok_24 = c.execute(
        "SELECT COUNT(*) FROM events WHERE category='timemachine' "
        "AND context_json LIKE '%timemachine_ok%' AND ts >= ?",
        (cutoff,)).fetchone()[0]

    # last 10 TM runs (any kind), error rate
    last10 = c.execute(
        "SELECT context_json FROM events WHERE category='timemachine' "
        "ORDER BY id DESC LIMIT 10").fetchall()
    err10 = sum(1 for r in last10 if "timemachine_error" in (r["context_json"] or ""))

    # auto-execute activity in last 24h (silence-failure basis)
    exec_24 = c.execute(
        "SELECT COUNT(*) FROM events WHERE (message LIKE 'AUTO_EXECUTE_EXECUTED%' "
        "OR message LIKE 'AUTO_EXECUTE_QUEUED%') AND ts >= ?",
        (cutoff,)).fetchone()[0]
    c.close()

    problems = []
    if err_24 > 0:
        problems.append(f"⚠️ *TM errors*: {err_24} in last 24h")
    if len(last10) >= 3 and err10 / len(last10) > 0.20:
        problems.append(f"⚠️ *TM error rate*: {err10}/{len(last10)} "
                        f"({err10/len(last10):.0%}) > 20% over last runs")
    if exec_24 > 0 and ok_24 == 0:
        problems.append(f"⚠️ *Silent TM*: {exec_24} auto-execute(s) in last 24h "
                        "but 0 timemachine_ok verdicts logged")

    if not problems:
        print("HEALTHY: no TM problems (silent)")
        return

    msg = "🚨 *Time Machine Health Alert*\n" + "\n".join(problems)
    msg += f"\n\nContext: err_24h={err_24}, ok_24h={ok_24}, " \
           f"auto-exec_24h={exec_24}, last10_err={err10}/{len(last10)}"

    # Cooldown gate
    state = read_state()
    last_sent = state.get("last_alert")
    if last_sent:
        try:
            last_dt = datetime.fromisoformat(last_sent)
            if (now - last_dt) < timedelta(hours=args.cooldown_hours):
                print(f"HEALTHY(quiet): alert suppressed by cooldown "
                      f"(last={last_sent})")
                return
        except Exception:
            pass

    if args.dry_run:
        print(msg)
        print("[dry-run] would send alert")
    else:
        sent = send_telegram(msg)
        print(f"ALERT sent={sent}")
        if sent:
            write_state({"last_alert": now.isoformat()})


if __name__ == "__main__":
    main()
