"""Stage 8 — demo performance report correctness tests (synthetic journal)."""
import sqlite3

from scripts.demo_performance_report import compute_metrics


def _journal_with_trades(tmp_path):
    db = tmp_path / "demo.db"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket INTEGER UNIQUE, symbol TEXT NOT NULL, side TEXT NOT NULL,
        volume REAL NOT NULL, entry_price REAL, exit_price REAL,
        sl REAL, tp REAL, status TEXT NOT NULL, magic INTEGER NOT NULL DEFAULT 100100,
        broker TEXT NOT NULL DEFAULT 'MT5', ts TEXT NOT NULL,
        updated_at TEXT NOT NULL, paper_realized_pnl REAL)""")
    conn.execute("""CREATE TABLE equity_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, equity REAL NOT NULL, balance REAL,
        margin REAL, open_risk REAL, open_positions INTEGER NOT NULL DEFAULT 0,
        ts TEXT NOT NULL, paper_only INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
        category TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'INFO',
        source TEXT NOT NULL DEFAULT 'engine', message TEXT NOT NULL,
        context_json TEXT NOT NULL DEFAULT '{}')""")
    conn.commit()
    return conn


def test_metrics_all_wins_and_one_loss(tmp_path):
    conn = _journal_with_trades(tmp_path)
    trades = [
        (1, "EURUSD", "BUY", 0.10, 1.1000, 1.1020, 1.0990, 1.1050, "CLOSED",
         100100, "MT5", "2026-11-02T08:00:00+00:00",
         "2026-11-02T14:00:00+00:00", 20.0),
        (2, "EURUSD", "SELL", 0.10, 1.1020, 1.1000, 1.1040, 1.0970, "CLOSED",
         100100, "MT5", "2026-11-03T09:00:00+00:00",
         "2026-11-03T11:00:00+00:00", 20.0),
        (3, "EURUSD", "BUY", 0.10, 1.1000, 1.1010, 1.0980, 1.1040, "CLOSED",
         100100, "MT5", "2026-11-04T10:00:00+00:00",
         "2026-11-04T12:00:00+00:00", 10.0),
        (4, "EURUSD", "BUY", 0.10, 1.1000, 1.0990, 1.0980, 1.1030, "CLOSED",
         100100, "MT5", "2026-11-05T10:00:00+00:00",
         "2026-11-05T13:00:00+00:00", -10.0),
    ]
    conn.executemany(
        "INSERT INTO trades (ticket, symbol, side, volume, entry_price, exit_price, "
        "sl, tp, status, magic, broker, ts, updated_at, paper_realized_pnl) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", trades)
    conn.commit()
    conn.row_factory = sqlite3.Row
    closed = conn.execute("SELECT * FROM trades WHERE status='CLOSED'").fetchall()
    equity = [(10000.0, "t0"), (10020.0, "t1"), (10040.0, "t2"),
              (10050.0, "t3"), (10040.0, "t4")]
    m = compute_metrics(closed, equity)
    assert m["trade_count"] == 4
    assert m["wins"] == 3
    assert m["losses"] == 1
    assert m["win_rate_pct"] == 75.0
    assert m["gross_profit"] == 50.0
    assert m["gross_loss"] == 10.0
    assert m["profit_factor"] == 5.0
    assert m["expectancy"] == 10.0
    assert m["max_drawdown_pct"] == 0.1
    assert m["avg_hold_hours"] == 3.25
    assert m["spread_cost_recorded"] is False
    assert m["slippage_recorded"] is False


def test_metrics_empty_journal(tmp_path):
    conn = _journal_with_trades(tmp_path)
    conn.commit()
    conn.row_factory = sqlite3.Row
    closed = conn.execute("SELECT * FROM trades WHERE status='CLOSED'").fetchall()
    m = compute_metrics(closed, [])
    assert m["trade_count"] == 0
    assert m["win_rate_pct"] == 0.0
    assert m["profit_factor"] == 0.0
    assert m["max_drawdown_pct"] == 0.0
    assert m["avg_hold_hours"] is None


def test_metrics_unresolved_pnl_excluded(tmp_path):
    conn = _journal_with_trades(tmp_path)
    # Closed trade with no realized pnl and no entry/exit -> unresolved.
    conn.execute(
        "INSERT INTO trades (ticket, symbol, side, volume, entry_price, exit_price, "
        "sl, tp, status, magic, broker, ts, updated_at, paper_realized_pnl) "
        "VALUES (9, 'EURUSD', 'BUY', 0.1, NULL, NULL, 1.09, 1.11, 'CLOSED', "
        "100100, 'MT5', 'now', 'now', NULL)")
    conn.commit()
    conn.row_factory = sqlite3.Row
    closed = conn.execute("SELECT * FROM trades WHERE status='CLOSED'").fetchall()
    m = compute_metrics(closed, [])
    assert m["trade_count"] == 1
    assert m["unresolved_pnl"] == 1
    assert m["wins"] == 0 and m["losses"] == 0
