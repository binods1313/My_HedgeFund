import sqlite3

import pytest

from engine.journal import Journal, MIGRATIONS, SCHEMA_VERSION, utc_now_iso


def _create_v4(path):
    with sqlite3.connect(path) as connection:
        for version in range(1, 5):
            for statement in MIGRATIONS[version]:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, utc_now_iso()),
            )
        connection.execute(
            "INSERT INTO risk_decisions (symbol, approved, reasons_json, ts) "
            "VALUES ('EURUSD', 1, '[]', ?)", (utc_now_iso(),),
        )


def test_v5_upgrade_preserves_old_decisions_without_authorizing_them(tmp_path):
    from engine.journal import ApprovalTokenError

    path = tmp_path / "v4.db"
    _create_v4(path)
    journal = Journal(path)
    assert journal.current_version() == SCHEMA_VERSION
    assert journal.query_one("SELECT order_fingerprint FROM risk_decisions")[
        "order_fingerprint"] is None
    with pytest.raises(ApprovalTokenError):
        journal.issue_human_approval(1, "fingerprint")
    assert journal.migrate() == SCHEMA_VERSION


def test_v5_failed_migration_rolls_back(tmp_path, monkeypatch):
    path = tmp_path / "v4.db"
    _create_v4(path)
    monkeypatch.setitem(MIGRATIONS, 5, [*MIGRATIONS[5], "INVALID SQL"])
    with pytest.raises(sqlite3.OperationalError):
        Journal(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 4
        columns = [row[1] for row in connection.execute("PRAGMA table_info(risk_decisions)")]
        assert "order_fingerprint" not in columns
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE name='human_approvals'").fetchone() is None
