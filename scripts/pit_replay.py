#!/usr/bin/env python
"""PIT-aware diagnostic replay (offline).

Compares three paths over the same bar history, strictly offline:

  A. Price-only offline replay (no enrichment at all)
  B. PIT-gated fixture replay (fixtures gated by available_at at each T)
  C. DELIBERATELY NONCAUSAL test-fixture path — labeled INVALID. It
     injects future-published fixtures regardless of availability to
     demonstrate the effect of contamination. Never treated as performance
     evidence.

Network-isolation: the offline paths never call the provider HTTP client.
This is enforced at runtime by monkeypatching providers._fetch_json to raise
before any evaluation.

Inputs (path args or defaults):
  --bars FILE   market bars JSON (MT5 history export format)
  --fixtures DIR  fixture directory (default: none -> A only)
  --symbol SYM  (default EURUSD)
  --window N    warm-up window in bars (default 300)

Output: a JSON report with per-bar candidate/agent availability, rejection
reasons, direction/score/confidence deltas across A/B/C, candidate counts,
persistent runs, and fixture/configuration hashes.

NOTE: the current market fixture is unsuitable for baseline-vs-brain
performance evaluation until its required fields and timestamps pass the
replay preflight; this script does not bypass that gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

def _bootstrap():
    repo = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo))

_bootstrap()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from engine.research.brain import Brain  # noqa: E402
from engine.research.fixtures import FixtureStore  # noqa: E402
from engine.research.pit import (  # noqa: E402
    MODE_OFFLINE_REPLAY,
    PitContext,
    PitHarness,
    VerdictProbe,
)

BAR_CLOSE_MINUTES = 15  # M15 bar close/availability offset from bar open


def load_bars(path: str) -> pd.DataFrame:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    # tolerant of both list-of-bars and {"bars": [...]} shapes
    bars = data if isinstance(data, list) else data.get("bars", data.get("data", []))
    df = pd.DataFrame(bars)
    #  time column: epoch seconds or ISO string
    if "time" not in df.columns:
        raise ValueError("bars JSON missing 'time' column")
    if df["time"].dtype.kind in "iu":
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    else:
        df["time"] = pd.to_datetime(df["time"], utc=True)
    for col in ("close", "high", "low", "tick_volume"):
        if col not in df.columns:
            raise ValueError(f"bars JSON missing required column: {col}")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    return df.reset_index(drop=True)


def close_time(row_ts: datetime) -> datetime:
    """Bar close/availability time = open + BAR_CLOSE_MINUTES."""
    return row_ts + timedelta(minutes=BAR_CLOSE_MINUTES)


def pit_context_for(bar_ts: datetime) -> PitContext:
    return PitContext(ts=close_time(bar_ts), mode=MODE_OFFLINE_REPLAY)


class DeniedNetwork(Exception):
    pass


class NetworkDenialGuard:
    """Recording network-denial guard with coverage beyond provider entry points.

    Unlike a raise-only guard, this one *records* each attempted network call
    into ``.attempts`` and then raises. That matters because production code
    may catch and swallow the exception (e.g. fail-open enrichment); in that
    case a raise-only guard would observe nothing. Recording allows tests to
    assert ``len(guard.attempts) == 0`` regardless of whether exceptions were
    caught.

    Coverage (patched while the guard is active):
    - provider entry points (``providers._fetch_json`` and the fetch_* layer)
    - ``urllib.request.urlopen`` (any URL open)
    - ``http.client.HTTPConnection.request`` (lower-level HTTP)
    - ``socket.create_connection`` / ``socket.socket.connect`` (raw TCP)
    """

    def __init__(self):
        self.attempts: list[dict] = []

    def _record(self, kind: str, detail: str):
        self.attempts.append({"kind": kind, "detail": detail})

    def __enter__(self):
        import engine.research.providers as pv
        import socket
        import urllib.request
        import http.client

        def deny_provider(action):
            def _deny(*a, **k):
                self._record("provider", action)
                raise DeniedNetwork(f"provider HTTP client called during offline replay: {action}")
            return _deny

        def deny_urlopen(*a, **k):
            self._record("urllib", str(a[0]) if a else "")
            raise DeniedNetwork("urllib.request.urlopen called during offline replay")

        def deny_http_request(self_, method, url, *a, **k):
            self._record("http.client", f"{method} {url}")
            raise DeniedNetwork("http.client request called during offline replay")

        def deny_create_connection(*a, **k):
            self._record("socket", f"create_connection {a[0] if a else ''}")
            raise DeniedNetwork("socket.create_connection called during offline replay")

        def deny_connect(self_, address):
            self._record("socket", f"connect {address}")
            raise DeniedNetwork("socket.connect called during offline replay")

        self._patch = [
            (pv, "_fetch_json", deny_provider("_fetch_json")),
            (pv, "fetch_events", deny_provider("fetch_events")),
            (pv, "fetch_sentiment", deny_provider("fetch_sentiment")),
            (pv, "fetch_fundamentals", deny_provider("fetch_fundamentals")),
            (urllib.request, "urlopen", deny_urlopen),
            (http.client.HTTPConnection, "request", deny_http_request),
            (socket, "create_connection", deny_create_connection),
            (socket.socket, "connect", deny_connect),
        ]
        self._originals = []
        for mod, attr, repl in self._patch:
            self._originals.append((mod, attr, getattr(mod, attr, None)))
            setattr(mod, attr, repl)
        return self

    def __exit__(self, exc_type, exc, tb):
        for mod, attr, orig in self._originals:
            if orig is not None:
                setattr(mod, attr, orig)
        return False


def run_path(symbol, df, store, ctx, label, future_override=False):
    """Run the real brain over bars with a gated/enriched context.

    Returns per-bar probes: {index: VerdictProbe}.
    """
    # window warm-up: only evaluate bars with >= window preceding bars
    results = {}
    window = 300
    # For C (noncausal), the store is pre-overridden to ignore availability
    # (serve every record regardless of ctx). This is the ONLY place the
    # contamination is introduced; it is never reused for A/B.
    if future_override:
        store = _unfiltered_store(store)
    brain = Brain(min_confidence=0.55, fixture_store=store)
    harness = PitHarness(evaluator=lambda s, d, at, c: brain.evaluate(
        s, d.iloc[: at + 1].reset_index(drop=True), c))
    for i in range(window - 1, len(df)):
        ts = df["time"].iloc[i].to_pydatetime()
        ctx_at = pit_context_for(ts)
        probe = harness.probe(df.iloc[: i + 1], ctx_at, at_index=i)
        results[int(i)] = probe
    return results


def _unfiltered_store(store):
    """Contamination-path store: every record eligible at ANY T (INVALID).

    Rebuilds each record with available_at pinned to epoch start, so the
    availability gate always passes. This is used ONLY for path C and is
    explicitly labeled noncausal/invalid.
    """
    from engine.research.fixtures import FixtureRecord, FixtureStore

    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    recs = []
    for (src, req), lst in store._records.items():
        for r in lst:
            recs.append(FixtureRecord(
                id=r.id, source=r.source, request=r.request, payload=r.payload,
                available_at=epoch, event_time=r.event_time,
                event_period=r.event_period, retrieval_at=r.retrieval_at,
                vintage=r.vintage, schema_version=r.schema_version,
            ))
    return FixtureStore(recs)


def summarize(results, reject_reasons=None):
    reasons = reject_reasons or {}
    n = len(results)
    if n == 0:
        return {"bars": 0, "candidates": 0, "buy": 0, "sell": 0,
                "hold": 0, "availability": {}, "rejections": reasons,
                "persistent_runs": 0, "mean_run_len": 0.0, "max_run_len": 0}
    dirs = [p.direction for p in results.values()]
    buy = dirs.count("BUY")
    sell = dirs.count("SELL")
    hold = dirs.count("HOLD")
    cand = [d for d in dirs if d in ("BUY", "SELL")]
    # persistent runs: consecutive candidate direction
    runs = []
    cur = None
    run_len = 0
    for d in dirs:
        if d in ("BUY", "SELL"):
            if d == cur:
                run_len += 1
            else:
                runs.append(run_len)
                cur = d
                run_len = 1
        else:
            runs.append(run_len)
            cur = None
            run_len = 0
    runs.append(run_len)
    runs = [r for r in runs if r > 0]
    max_run = max(runs) if runs else 0
    mean_run = float(np.mean(runs)) if runs else 0.0
    # availability per agent (ok=True rate)
    avail = {}
    for p in results.values():
        for ag, ok in p.agent_ok.items():
            c = avail.setdefault(ag, [0, 0])
            c[0] += 1
            if ok:
                c[1] += 1
    avail_rate = {ag: round(c[1] / c[0], 4) for ag, c in avail.items()}
    return {"bars": n, "candidates": len(cand), "buy": buy, "sell": sell,
            "hold": hold, "availability": avail_rate, "rejections": reasons,
            "persistent_runs": len(runs), "mean_run_len": round(mean_run, 3),
            "max_run_len": max_run}


def hash_of(path):
    if not path:
        return None
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bars", required=True)
    ap.add_argument("--fixtures", default=None)
    ap.add_argument("--symbol", default="EURUSD")
    ap.add_argument("--window", type=int, default=300)
    args = ap.parse_args()

    df = load_bars(args.bars)
    store = FixtureStore.load_dir(args.fixtures) if args.fixtures else None
    if store is None:
        store = FixtureStore.empty()

    guard = NetworkDenialGuard()
    with guard:
        path_a = run_path(args.symbol, df, FixtureStore.empty(), None, "A")
        path_b = run_path(args.symbol, df, store, None, "B")
        path_c = run_path(args.symbol, df, store, None, "C", future_override=True)

    # deltas A vs B over common bars
    common = sorted(set(path_a) & set(path_b) & set(path_c))
    deltas_ab = []
    deltas_bc = []
    # per-agent label/score deltas for B vs C (contamination visibility)
    agent_deltas_bc = []

    def _agent_index(probe):
        return {a.get("agent"): a for a in probe.agents_raw}

    for i in common:
        pa, pb, pc = path_a[i], path_b[i], path_c[i]
        d_ab = PitHarness.compare(pa, pb)
        d_bc = PitHarness.compare(pb, pc)
        if d_ab:
            deltas_ab.append({"bar": i, "diffs": d_ab})
        if d_bc:
            deltas_bc.append({"bar": i, "diffs": d_bc})
        idx_b, idx_c = _agent_index(pb), _agent_index(pc)
        for ag in set(idx_b) | set(idx_c):
            ab, ac = idx_b.get(ag), idx_c.get(ag)
            if ab is None or ac is None:
                continue
            label_diff = ab.get("label") != ac.get("label")
            score_diff = ab.get("score") != ac.get("score")
            ok_diff = ab.get("ok") != ac.get("ok")
            if label_diff or score_diff or ok_diff:
                agent_deltas_bc.append({
                    "bar": i, "agent": ag,
                    "B": {"ok": ab.get("ok"), "label": ab.get("label"),
                           "score": ab.get("score")},
                    "C": {"ok": ac.get("ok"), "label": ac.get("label"),
                           "score": ac.get("score")},
                })

    if len(guard.attempts) > 0:
        print("FATAL: network attempts recorded during offline replay:",
              json.dumps(guard.attempts[:10], default=str), file=sys.stderr)
        return 2

    report = {
        "meta": {
            "symbol": args.symbol,
            "bars_file": args.bars,
            "bars_hash": hash_of(args.bars),
            "fixtures_dir": args.fixtures,
            "bars": len(df),
            "window": args.window,
            "mode": MODE_OFFLINE_REPLAY,
            "bar_close_minutes": BAR_CLOSE_MINUTES,
            "note": "offline; network denied; current-market cache unused",
        },
        "network_isolation": {
            "guard": "NetworkDenialGuard (provider + urllib + http.client + socket)",
            "attempts": guard.attempts,
            "attempt_count": len(guard.attempts),
        },
        "path_A_price_only": summarize(path_a),
        "path_B_pit_fixtures": summarize(path_b),
        "path_C_noncausal_INVALID": summarize(path_c),
        "deltas_A_vs_B": {"count": len(deltas_ab), "bars": deltas_ab[:50]},
        "deltas_B_vs_C": {"count": len(deltas_bc), "bars": deltas_bc[:50]},
        "agent_deltas_B_vs_C": {
            "count": len(agent_deltas_bc), "bars": agent_deltas_bc[:50]},
        "limitations": [
            "Path C is DELIBERATELY noncausal and labeled INVALID; not "
            "performance evidence.",
            "Current market fixture unsuitable for baseline-vs-brain until "
            "required fields/timestamps pass preflight; not bypassed.",
        ],
    }
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
