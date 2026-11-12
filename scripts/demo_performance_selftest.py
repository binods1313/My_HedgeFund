"""Build a synthetic journal with a handful of closed trades + equity snapshots,
then run demo_performance_report against it. Read-only reporting proof."""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from scripts.demo_performance_report import main as report_main  # noqa: E402

tmp = tempfile.mkdtemp(prefix="stage8_perf_")
db = os.path.join(tmp, "demo.db")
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

# 4 closed trades: 3 wins, 1 loss (realized pnl stored).
trades = [
    (1, "EURUSD", "BUY", 0.10, 1.1000, 1.1020, 1.0990, 1.1050, "CLOSED", 100100, "MT5",
     "2026-11-02T08:00:00+00:00", "2026-11-02T14:00:00+00:00", 20.0),
    (2, "EURUSD", "SELL", 0.10, 1.1020, 1.1000, 1.1040, 1.0970, "CLOSED", 100100, "MT5",
     "2026-11-03T09:00:00+00:00", "2026-11-03T11:00:00+00:00", 20.0),
    (3, "EURUSD", "BUY", 0.10, 1.1000, 1.1010, 1.0980, 1.1040, "CLOSED", 100100, "MT5",
     "2026-11-04T10:00:00+00:00", "2026-11-04T12:00:00+00:00", 10.0),
    (4, "EURUSD", "BUY", 0.10, 1.1000, 1.0990, 1.0980, 1.1030, "CLOSED", 100100, "MT5",
     "2026-11-05T10:00:00+00:00", "2026-11-05T13:00:00+00:00", -10.0),
]
conn.executemany(
    "INSERT INTO trades (ticket, symbol, side, volume, entry_price, exit_price, "
    "sl, tp, status, magic, broker, ts, updated_at, paper_realized_pnl) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", trades)

equity = [
    (10000.0, "2026-11-01T00:00:00+00:00"),
    (10020.0, "2026-11-02T14:00:00+00:00"),
    (10040.0, "2026-11-03T11:00:00+00:00"),
    (10050.0, "2026-11-04T12:00:00+00:00"),
    (10040.0, "2026-11-05T13:00:00+00:00"),
]
conn.executemany(
    "INSERT INTO equity_snapshots (equity, ts) VALUES (?,?)", equity)
conn.commit()
conn.close()

print(f"journal: {db}\n")
rc = report_main(["--db", db])
print(f"\nreport exit={rc}")
sys.exit(rc)
