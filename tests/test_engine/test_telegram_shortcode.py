"""Short-code Telegram approval replies.

The approval prompt shows a 6-char pure-hex code (tail of the
dash-stripped decision id) so the operator can reply `YES abc123`
without copying the full 36-char UUID. The engine resolves the short
code to the full decision id — only when it matches exactly one
actionable (PENDING/HOLD) signal.
"""
from __future__ import annotations

from engine.journal import Journal
from engine.notifications.telegram_service import PendingTrade, _build_approval_message, _short_code


def _signal(decision_id: str, status: str, journal: Journal, symbol: str = "EURUSD") -> None:
    journal.execute(
        "INSERT INTO signals (symbol, direction, score, bar_ts, ts, "
        "decision_id, status, strategy, timeframe, entry_price, stop_loss, "
        "take_profit, volume, expires_at, blocks_json, is_test, strategy_version) "
        "VALUES (?, 'BUY', 1.0, 1_750_000_000, "
        "'2026-11-04T10:00:00+00:00', ?, ?, 'confluence', 'M15', "
        "1.0810, 1.0800, 1.0830, 0.1, "
        "'2026-11-04T10:15:00+00:00', '{}', 0, '1.0.0')",
        (symbol, decision_id, status),
    )


def _make_engine(journal: Journal):
    # Instantiate the real resolver without booting the engine: borrow the
    # method from the Engine class via a lightweight object.
    import engine.__main__ as main

    class Probe:
        def __init__(self, journal):
            self.journal = journal

    probe = Probe(journal)
    # `_resolve_decision_id` only touches self.journal — safe to reuse.
    probe._resolve_decision_id = main.Engine._resolve_decision_id.__get__(probe)
    return probe


def test_short_code_is_pure_hex_tail():
    did = "7c9e23c4-fb9e-54de-825c-728a209971d4"
    code = _short_code(did)
    assert code == did.replace("-", "")[-6:]
    assert all(c in "0123456789abcdef" for c in code)


def test_message_includes_short_code():
    trade = PendingTrade(
        trade_id="7c9e23c4-fb9e-54de-825c-728a209971d4",
        symbol="EURUSD", direction="SELL", entry=0.68032,
        stop_loss=0.6829, take_profit=0.67514, lot_size=1.0,
        confidence=100.0, rationale="SELL EURUSD confluence 100%",
    )
    msg = _build_approval_message(trade)
    code = _short_code(trade.trade_id)
    assert f"Short code: {code}" in msg
    assert f"YES {code}" in msg
    assert f"NO {code}" in msg
    assert f"HOLD {code}" in msg


def test_resolve_full_uuid(tmp_path):
    journal = Journal(tmp_path / "j.db")
    did = "7c9e23c4-fb9e-54de-825c-728a209971d4"
    _signal(did, "PENDING", journal)
    engine = _make_engine(journal)
    assert engine._resolve_decision_id(did) == did


def test_resolve_short_code_unique(tmp_path):
    journal = Journal(tmp_path / "j.db")
    did = "7c9e23c4-fb9e-54de-825c-728a209971d4"
    _signal(did, "PENDING", journal)
    engine = _make_engine(journal)
    code = _short_code(did)
    assert engine._resolve_decision_id(code) == did


def test_resolve_short_code_ambiguous_returns_none(tmp_path):
    journal = Journal(tmp_path / "j.db")
    did1 = "7c9e23c4-fb9e-54de-825c-728a209971d4"
    did2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeee971d4"
    _signal(did1, "PENDING", journal)
    _signal(did2, "PENDING", journal, symbol="GBPUSD")
    engine = _make_engine(journal)
    # Both share the same 6-char tail -> ambiguous -> None.
    assert engine._resolve_decision_id("971d4") is None


def test_resolve_unknown_returns_none(tmp_path):
    journal = Journal(tmp_path / "j.db")
    did = "7c9e23c4-fb9e-54de-825c-728a209971d4"
    _signal(did, "PENDING", journal)
    engine = _make_engine(journal)
    assert engine._resolve_decision_id("zzzzzz") is None
