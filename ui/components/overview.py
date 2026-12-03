"""Main landing overview: account strip, watchlist table, positions, activity.

A Vector-style overview-first view. Reads the same read-only snapshot and
journal as the rest of the app; makes no engine calls. Empty states are
rendered explicitly (no bare 0s / N/A columns).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from formatting import format_margin_level, format_money
from ui.components.cards import accent_card, render_html_table
from ui.components.snapshot import RunSnapshot


def _journal_path() -> Path:
    from ui.data_access import _configured_db_path
    return _configured_db_path()


def _read_latest_scan_status() -> dict[str, tuple[str, str, str]]:
    """symbol -> latest scan status/reason from scan_symbols."""
    try:
        con = sqlite3.connect(f"file:{_journal_path()}?mode=ro", uri=True)
        cur = con.cursor()
        rows = cur.execute(
            "SELECT symbol, status, reason, bar_ts, ts FROM scan_symbols "
            "WHERE id IN (SELECT MAX(id) FROM scan_symbols GROUP BY symbol)"
        ).fetchall()
        con.close()
        return {r[0]: (r[1], r[2] or "", r[4]) for r in rows}
    except Exception:
        return {}


def _read_latest_signal_decisions() -> dict[str, dict]:
    """symbol -> latest signal row (status, direction, ts)."""
    try:
        con = sqlite3.connect(f"file:{_journal_path()}?mode=ro", uri=True)
        cur = con.cursor()
        rows = cur.execute(
            "SELECT symbol, status, direction, ts FROM signals "
            "WHERE id IN (SELECT MAX(id) FROM signals GROUP BY symbol)"
        ).fetchall()
        con.close()
        return {r[0]: {"status": r[1], "direction": r[2], "ts": r[3]}
                for r in rows}
    except Exception:
        return {}


def _read_recent_events(limit: int = 12) -> pd.DataFrame:
    try:
        from ui.data_access import get_recent_events
        return get_recent_events(limit)
    except Exception:
        return pd.DataFrame(
            columns=["id", "ts", "category", "severity", "source", "message",
                     "context_json"])


def render_account_strip(snapshot: RunSnapshot) -> None:
    account = snapshot.account
    currency = account.currency or "$"
    cols = st.columns(6, gap="small")
    vals = [
        ("Balance", format_money(account.balance, currency) if account.balance is not None else "—", "green"),
        ("Equity", format_money(account.equity, currency) if account.equity is not None else "—", "green"),
        ("Open P&L", format_money(account.open_pnl, currency) if account.open_pnl is not None else "—", "green"),
        ("Margin used", format_money(account.margin_used, currency) if account.margin_used is not None else "—", "cyan"),
        ("Free margin", format_money(account.free_margin, currency) if account.free_margin is not None else "—", "cyan"),
        ("Margin level", format_margin_level(account.margin_used, account.margin_level), "cyan"),
    ]
    for col, (label, value, accent) in zip(cols, vals):
        with col:
            with accent_card(accent, f"ov-{label.lower().replace(' ', '-')}"):
                st.metric(label, value)
    # status strip
    eng = "● ONLINE" if account.engine_online else "○ OFFLINE"
    mode = str(account.mode or "—")
    st.caption(f"{eng}  ·  engine {account.engine_state or '—'.upper()}  ·  mode {mode}")


def render_watchlist(symbols: list[str]) -> None:
    statuses = _read_latest_scan_status()
    decisions = _read_latest_signal_decisions()
    rows = []
    for s in symbols:
        st_, reason, ts = statuses.get(s, ("", "", ""))
        dec = decisions.get(s, {})
        rows.append({
            "Symbol": s,
            "Scan": (st_ or reason or "—"),
            "Last bar": (datetime.fromtimestamp(int(ts.split("+")[0])).strftime("%m-%d %H:%M")
                         if isinstance(ts, str) and ts.split("+")[0].isdigit() else "—"),
            "Signal": (f"{dec.get('direction','')} {dec.get('status','')}".strip()
                       if dec else "—"),
        })
    df = pd.DataFrame(rows)
    with accent_card("violet", "ov-watchlist"):
        st.subheader("Watchlist")
        st.caption("Latest scan outcome and signal status per instrument")
        render_html_table(df, empty="No configured symbols")


def render_positions(snapshot: RunSnapshot) -> None:
    with accent_card("violet", "ov-positions"):
        st.subheader("Open Positions")
        if snapshot.positions is None or snapshot.positions.empty:
            st.info("No open positions. New signals flow through approval → demo execution.")
        else:
            render_html_table(snapshot.positions)


def render_activity(snapshot: RunSnapshot) -> None:
    events = snapshot.events if snapshot.events is not None else _read_recent_events()
    with accent_card("green", "ov-activity"):
        st.subheader("Recent Activity")
        if events.empty:
            st.caption("No journal events yet.")
        else:
            view = events.head(12)[["ts", "severity", "category", "message"]].copy()
            view["message"] = view["message"].astype(str).str.slice(0, 90)
            render_html_table(view)


def render_overview(snapshot: RunSnapshot, symbols: list[str]) -> None:
    st.subheader("Command Center")
    # Account strip intentionally NOT rendered here: the global header already
    # shows balance/equity/margin/etc at the top of every page. Rendering a
    # second copy here duplicated those metrics on the Exchange tab.
    render_watchlist(symbols)
    left, right = st.columns([3, 2], gap="medium")
    with left:
        render_positions(snapshot)
    with right:
        render_activity(snapshot)
