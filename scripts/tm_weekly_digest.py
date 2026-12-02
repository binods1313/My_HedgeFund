#!/usr/bin/env python3
"""Weekly Time Machine calibration digest for Telegram (read-only).

Computes the same calibration stats as scripts/tm_calibration_readonly.py and
sends a concise summary to the configured Telegram chat. Strictly read-only
against the live journal (PRAGMA query_only=ON) — it never writes to the DB,
never restarts anything, and never touches the trading loop.

Usage:
    python -m scripts.tm_weekly_digest                 # compute + send
    python -m scripts.tm_weekly_digest --dry-run       # print instead of send
    python -m scripts.tm_weekly_digest --db <path>

Schedule (Windows): create a scheduled task to run every Sunday. Example:
    schtasks /Create /SC WEEKLY /D SUN /ST 09:00 \
      /TN "HedgeFund TM Digest" \
      /TR "E:\\HedgeFund_Binod_v2\\.venv\\Scripts\\python.exe -m scripts.tm_weekly_digest"
Or via Hermes cronjob_manage with the same command.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO / "data" / "engine_demo_validation.db"
DEFAULT_ENV = REPO / ".env"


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


def iso_parse(s: str) -> datetime:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)


def is_manual_verification(ev) -> bool:
    return ev["decision_id"] is None and ev["seed"] == 19 and ev["symbol"] == "EURUSD"


def realized_r_multiple(trade) -> float | None:
    entry, sl, tp, exit_px = trade["entry_price"], trade["sl"], trade["tp"], trade["exit_price"]
    if entry is None or exit_px is None or sl is None or tp is None:
        return None
    try:
        entry, sl, tp, exit_px = map(float, (entry, sl, tp, exit_px))
    except Exception:
        return None
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    return (exit_px - entry) / risk if trade["side"] in ("BUY", "buy", "LONG") \
        else (entry - exit_px) / risk


def compute_stats(db_path: Path) -> dict:
    c = open_ro(db_path)
    ok_events, err_events = [], []
    for r in c.execute(
            "SELECT id, ts, message, context_json FROM events "
            "WHERE category='timemachine' ORDER BY id"):
        try:
            ctx = json.loads(r["context_json"]) if r["context_json"] else {}
        except Exception:
            ctx = {}
        ev = {"ts": r["ts"], "ctx": ctx, "symbol": ctx.get("symbol"),
              "seed": ctx.get("seed"), "decision_id": ctx.get("decision_id"),
              "p_target": ctx.get("p_target"), "p_stop": ctx.get("p_stop"),
              "p_neither": ctx.get("p_neither"), "p_green": ctx.get("p_green"),
              "avg_R": ctx.get("avg_R"), "verdict": ctx.get("verdict")}
        if ctx.get("kind") == "timemachine_ok":
            ok_events.append(ev)
        else:
            err_events.append(ev)

    live_ok = [e for e in ok_events if not is_manual_verification(e)]
    trades = [dict(x) for x in c.execute("SELECT * FROM trades")]
    # E2E_* records are synthetic manual test fills — never counted.
    closed = [t for t in trades if t["status"] in ("CLOSED", "closed")
              and not str(t.get("ticket") or "").startswith(("777", "E2E"))
              and "E2E" not in str(t.get("comment") or "")]

    matched = []
    for ev in live_ok:
        ev_ts = iso_parse(ev["ts"])
        best, best_delta = None, None
        for t in closed:
            if (t["symbol"] or "").upper() != (ev["symbol"] or "").upper():
                continue
            delta = (iso_parse(t["ts"]) - ev_ts).total_seconds()
            if delta >= 0 and (best_delta is None or delta < best_delta):
                best, best_delta = t, delta
        if best is not None:
            matched.append({"ev": ev, "trade": best})

    n = len(matched)
    wins = sum(1 for m in matched if (m["trade"].get("paper_realized_pnl") or 0) > 0)
    rs = [realized_r_multiple(m["trade"]) for m in matched]
    rs = [r for r in rs if r is not None]
    net_r = sum(rs) if rs else 0.0

    low = [m for m in matched if (m["ev"]["p_target"] or 0) < 0.45]
    high = [m for m in matched if (m["ev"]["p_target"] or 0) >= 0.45]
    low_wr = sum(1 for m in low if (m["trade"].get("paper_realized_pnl") or 0) > 0) / len(low) if low else None
    high_wr = sum(1 for m in high if (m["trade"].get("paper_realized_pnl") or 0) > 0) / len(high) if high else None

    avg_p = sum(m["ev"]["p_target"] or 0 for m in matched) / n if n else None
    c.close()
    return {
        "ok_raw": len(ok_events), "ok_manual": len(ok_events) - len(live_ok),
        "ok_live": len(live_ok), "err": len(err_events),
        "trades": len(trades), "closed": len(closed), "matched": n,
        "wins": wins, "net_r": net_r,
        "avg_p_target": avg_p, "low_n": len(low), "high_n": len(high),
        "low_wr": low_wr, "high_wr": high_wr,
    }


def build_message(s: dict) -> str:
    lines = [
        "📊 *Time Machine Weekly Digest*",
        "HedgeFund (engine_demo_validation.db)",
        "",
        f"Live verdicts: {s['ok_live']} (ok={s['ok_raw']}, "
        f"manual={s['ok_manual']}, err={s['err']})",
        f"Closed trades: {s['closed']} | matched: {s['matched']}",
        f"Wins: {s['wins']} | win rate: {s['wins']/s['matched']:.0%}" if s["matched"] else "Wins: n/a (no matches)",
        f"Avg predicted p_target: {s['avg_p_target']:.3f}" if s["avg_p_target"] is not None else "Avg predicted p_target: n/a",
        f"Net R (matched): {s['net_r']:.2f}",
        f"Wins: {s['wins']} | win rate: {s['wins']/s['matched']:.0%}" if s["matched"] else "Wins: n/a (no matches)",
        "",
        "Calibration separation (p_target<45% vs >=45%):",
        f"  p<45: n={s['low_n']}, win rate={s['low_wr']:.0%}" if s["low_wr"] is not None else "  p<45: n/a",
        f"  p>=45: n={s['high_n']}, win rate={s['high_wr']:.0%}" if s["high_wr"] is not None else "  p>=45: n/a",
        "",
    ]
    # dedupe accidental repeated win line
    seen = set()
    out = []
    for ln in lines:
        if ln not in seen:
            out.append(ln)
            seen.add(ln)
    if s["matched"] < 20:
        out.append("⚠️ Sample < 20 — treat stats as preliminary.")
    return "\n".join(out)


def send_telegram(text: str, dry_run: bool) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        if not dry_run:
            print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set; showing message only")
        return False
    if dry_run:
        return True
    import urllib.request
    data = json.dumps({"chat_id": int(chat), "text": text,
                        "parse_mode": "MarkdownV2"}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read()).get("ok", False)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    load_env(DEFAULT_ENV)
    stats = compute_stats(args.db)
    msg = build_message(stats)

    # Append the $160k milestone tracker (read-only; both accounts).
    try:
        import subprocess
        track_dir = Path(__file__).resolve().parent
        track = subprocess.run(
            [str(REPO / ".venv" / "Scripts" / "python.exe"),
             str(track_dir / "milestone_tracker.py")],
            capture_output=True, text=True, timeout=120)
        if track.returncode == 0 and track.stdout.strip():
            msg += "\n\n" + track.stdout.strip()
        else:
            msg += "\n\n(milestone tracker unavailable)"
    except Exception:
        msg += "\n\n(milestone tracker unavailable)"

    print(msg)
    if not args.dry_run:
        ok = send_telegram(msg, dry_run=False)
        print(f"\n[telegram] sent={ok}")


if __name__ == "__main__":
    main()
