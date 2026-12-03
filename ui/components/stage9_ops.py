"""Stage 9 Operations Dashboard — read-only streamlit views.

Displays journal-derived evidence for the forward validation session. No
writes, no strategy/execution/risk changes — dashboard only.
"""
from __future__ import annotations

import html

import streamlit as st

from ui.components.cards import accent_card
from ui.stage9_ops_data import (
    ops_db_path,
    read_approval_queue,
    read_candidates,
    read_near_misses,
    read_scanner_health,
    read_validation_metrics,
)

# Projected approval rate (from stage9_trade_rate_projection.md, mid/CI).
_PROJECTED_APPROVALS_DAY = 10.5
_APPROVAL_RANGE = (1.9, 57.0)


def _days_to(n: int) -> tuple[float, float, float]:
    best = n / _APPROVAL_RANGE[1]
    exp = n / _PROJECTED_APPROVALS_DAY
    slow = n / _APPROVAL_RANGE[0]
    return best, exp, slow


def render_stage9_ops() -> None:
    db = ops_db_path()
    st.caption(f"Stage 9 forward validation · journal: `{db}` · read-only")
    if not db.exists():
        st.warning("No validation journal found yet — run the demo engine first.")
        return

    st.subheader("📡 Validation Metrics")
    _render_metrics()

    st.subheader("🧭 Timeline Projection")
    _render_timeline()

    st.subheader("❤️ Scanner Health")
    _render_scanner_health()

    st.subheader("🟢 Live Candidate Feed")
    _render_candidate_feed()

    st.subheader("🟡 Near-Miss Feed")
    _render_near_miss_feed()

    st.subheader("⏳ Approval Queue")
    _render_approval_queue()

    st.subheader("🔍 Candidate Detail")
    _render_candidate_detail()


def _render_metrics() -> None:
    m = read_validation_metrics()
    cols = st.columns(6)
    cells = [
        ("Candidates", m["candidates"]), ("Approvals sent", m["approvals_sent"]),
        ("Approvals accepted", m["approvals_accepted"]),
        ("Trades executed", m["trades_executed"]),
        ("Open positions", m["open_positions"]),
        ("Closed positions", m["closed_positions"]),
    ]
    for col, (label, value) in zip(cols, cells):
        with col:
            with accent_card("cyan", f"metrics-{label}"):
                st.markdown(
                    f'<div class="metric-card-label">{html.escape(label)}</div>',
                    unsafe_allow_html=True)
                st.write(str(value))
    st.caption(
        "Trades executed = broker-confirmed fills in the trade ledger "
        "(0 means no fill yet; attempts/failures are not counted). "
        "Approvals accepted = approval tokens issued as candidates are "
        "processed (auto-execute or manual) — not a request for your action."
    )


def _render_timeline() -> None:
    cols = st.columns(3)
    for n, col in zip((50, 100, 200), cols):
        best, exp, slow = _days_to(n)
        with col:
            with accent_card("green", f"timeline-{n}"):
                st.markdown(f"**→ {n} trades**")
                st.caption(
                    f"best {best:.1f}d · expected {exp:.1f}d · slow {slow:.1f}d")
    st.caption(
        f"Projected approvals/day ≈ {_PROJECTED_APPROVALS_DAY} "
        f"(range {_APPROVAL_RANGE[0]:.1f}–{_APPROVAL_RANGE[1]:.0f}) — "
        "from stage9_trade_rate_projection.md under the frozen strategy."
    )


def _render_scanner_health() -> None:
    h = read_scanner_health()
    cols = st.columns(6)
    cells = [
        ("Scans today", h["scans_today"]), ("Evals today", h["evals_today"]),
        ("3/5", h["a3"]), ("4/5", h["a4"]), ("5/5", h["a5"]),
        ("Last eval", (h["last_eval"] or "—")[11:19]),
    ]
    for col, (label, value) in zip(cols, cells):
        with col:
            with accent_card("violet", f"scanner-{label}"):
                st.markdown(
                    f'<div class="metric-card-label">{html.escape(label)}</div>',
                    unsafe_allow_html=True)
                st.write(str(value))


def _render_candidate_feed() -> None:
    cands = read_candidates(limit=60)
    if not cands:
        st.info("No candidates yet.")
        return
    rows = [
        {
            "ts": c["ts"][11:19], "symbol": c["symbol"],
            "direction": c["direction"], "confidence": f"{c['score']:.2f}" if c.get("score") is not None else "",
            "confluence": f"{c['confluence']}/5", "status": c["status"],
        }
        for c in cands
    ]
    st.dataframe(rows, width="stretch", hide_index=True)


def _render_near_miss_feed() -> None:
    nm = read_near_misses(limit=80)
    if not nm:
        st.info("No near-misses (≥3/5) in recent evaluations.")
        return
    st.dataframe(nm, width="stretch", hide_index=True)


def _render_approval_queue() -> None:
    q = read_approval_queue(limit=40)
    if not q:
        st.info("No pending approvals.")
        return
    st.dataframe(q, width="stretch", hide_index=True)


def _render_candidate_detail() -> None:
    cands = read_candidates(limit=200)
    if not cands:
        return
    options = {
        f"#{c['id']} {c['symbol']} {c['direction'] or '—'} {c['ts'][11:19]}": c
        for c in cands
    }
    sel = st.selectbox("Select candidate", list(options.keys()))
    c = options[sel]
    col1, col2 = st.columns(2)
    with col1:
        st.write("Symbol", c["symbol"])
        st.write("Direction", c["direction"])
        st.write("Confidence", f"{c['score']:.2f}" if c.get("score") is not None else "")
        st.write("Status", c["status"])
    with col2:
        st.write("Lot size", c.get("volume"))
        st.write("Risk %", "—")
        st.write("SL", c.get("stop_loss"))
        st.write("TP", c.get("take_profit"))
    st.caption("Confluence blocks")
    blocks = c.get("blocks") or []
    if blocks:
        for b in blocks:
            mark = "✅" if b.get("agrees") else "❌"
            st.write(f"{mark} **{b.get('name')}** — {b.get('detail', '')}")
    else:
        st.write("(no block detail stored for this row)")
