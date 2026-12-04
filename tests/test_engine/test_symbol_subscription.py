"""Regression tests for Market Watch subscription (STALE_QUOTE fix).

The live engine reported STALE_QUOTE for crosses and metals while USD-majors
were fine — the signature of symbols never subscribed in Market Watch.
MetaTrader5 only streams ticks for selected symbols; symbol_info_tick() then
returns None, which the snapshot marks stale.

The fix:
  1. `_preload_specs` selects every configured symbol (symbol_select(True)).
  2. The gateway snapshot subscribes each symbol before reading its tick and
     re-fetches once when the first read returns no tick.

These tests prove the fix with a fake terminal that withholds ticks until a
symbol has been selected, exactly like a real unsubscribed symbol.
"""
from __future__ import annotations

import time

import pytest

from engine.gateway import Gateway
from engine.journal import Journal
from engine.scan_cycle import _preload_specs
from tests.test_engine.fake_mt5 import FakeMT5, FakeSymbolInfo, FakeTick

# Synthetic credentials for the fake terminal (same convention as
# test_gateway.py: never a real credential shape).
TEST_LOGIN = 999999999
TEST_SECRET = "synthetic"
TEST_SERVER = "MetaQuotes-Demo"

SYMBOLS = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCAD", "USDCHF", "AUDUSD", "NZDUSD",
    "EURGBP", "EURJPY", "GBPJPY", "AUDJPY", "CHFJPY",
    "XAUUSD", "XAUAUD", "XAUEUR", "XAGUSD",
]


class FakeMT5UnsubscribedTick(FakeMT5):
    """FakeMT5 whose symbols return no tick until explicitly selected.

    `symbol_info_tick` returns the tick only after `symbol_select(name, True)`
    has been called for that symbol. `tick_delay_selects` makes the first
    tick read *after* selection still return None, to exercise the snapshot's
    single re-fetch path.
    """

    def __init__(self, tick_delay_selects: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.selected: set[str] = set()
        self.select_calls: list[str] = []
        self.tick_reads: dict[str, int] = {}
        self.tick_delay_selects = tick_delay_selects
        self._first_tick_after_select_consumed: set[str] = set()

    def symbol_select(self, symbol, select=True):
        self._log("symbol_select", symbol, select)
        self.select_calls.append(str(symbol))
        if select:
            self.selected.add(str(symbol))
        else:
            self.selected.discard(str(symbol))
        return True

    def symbol_info_tick(self, symbol):
        self._log("symbol_info_tick", symbol)
        s = str(symbol)
        self.tick_reads[s] = self.tick_reads.get(s, 0) + 1
        if s not in self.selected:
            return None
        if self.tick_delay_selects and s not in self._first_tick_after_select_consumed:
            self._first_tick_after_select_consumed.add(s)
            return None
        return FakeTick()


@pytest.fixture
def journal(tmp_path):
    j = Journal(tmp_path / "engine.db")
    yield j
    j.close()


def make_gateway(mt5, journal):
    gw = Gateway(
        call_timeout=0.4,
        backoff=(1, 2, 4),
        login=TEST_LOGIN,
        password=TEST_SECRET,
        server=TEST_SERVER,
        mt5_module=mt5,
        journal=journal,
    )
    gw.start()
    gw.ensure_connected()
    return gw


class TestPreloadSpecsSubscribesAllSymbols:
    def test_preload_selects_all_configured_symbols(self, journal):
        mt5 = FakeMT5UnsubscribedTick()
        gw = make_gateway(mt5, journal)

        class RiskEngine:
            def __init__(self):
                self._specs = {}
                self.captured = None

            def set_symbol_specs(self, specs):
                self.captured = specs

        risk = RiskEngine()
        try:
            _preload_specs(journal, risk, gw, SYMBOLS)
        finally:
            gw.stop()

        # Every configured symbol must have been selected.
        assert set(mt5.select_calls) == set(SYMBOLS)
        assert mt5.selected == set(SYMBOLS)
        # Tick specs for every symbol must have been cached.
        assert risk.captured is not None
        assert set(risk.captured.keys()) == set(SYMBOLS)

    def test_preload_skips_already_cached_symbols(self, journal):
        mt5 = FakeMT5UnsubscribedTick()
        gw = make_gateway(mt5, journal)

        class RiskEngine:
            def __init__(self):
                self._specs = {"EURUSD": {"trade_tick_value": 1.0,
                                          "trade_tick_size": 0.00001}}
                self.captured = None

            def set_symbol_specs(self, specs):
                self.captured = specs

        risk = RiskEngine()
        try:
            _preload_specs(journal, risk, gw, SYMBOLS)
        finally:
            gw.stop()

        # Already-cached EURUSD is not re-probed; the other 15 are selected.
        assert "EURUSD" not in mt5.select_calls
        assert set(mt5.select_calls) == set(SYMBOLS) - {"EURUSD"}
        assert set(risk.captured.keys()) == set(SYMBOLS)


class TestSnapshotSubscribesAndRefetches:
    def test_snapshot_not_stale_for_unsubscribed_symbols(self, journal):
        mt5 = FakeMT5UnsubscribedTick()
        gw = make_gateway(mt5, journal)
        try:
            snap = gw.snapshot(SYMBOLS)
        finally:
            gw.stop()

        # With the fix, every symbol gets selected and therefore a tick; none
        # may be stale.
        assert set(mt5.select_calls) == set(SYMBOLS)
        for name in SYMBOLS:
            view = snap["symbols"][name]
            assert view["stale"] is False, f"{name} marked stale despite selection"
            assert view["bid"] is not None
            assert view["ask"] is not None

    def test_snapshot_refetches_once_when_first_tick_missing(self, journal):
        # Delayed ticks: even after selection the first read returns None, so
        # the snapshot must re-select and re-fetch before marking stale.
        mt5 = FakeMT5UnsubscribedTick(tick_delay_selects=True)
        gw = make_gateway(mt5, journal)
        try:
            snap = gw.snapshot(SYMBOLS)
        finally:
            gw.stop()

        for name in SYMBOLS:
            view = snap["symbols"][name]
            assert view["stale"] is False, f"{name} stale after single re-fetch"
            # Re-fetch happened: at least two tick reads per symbol.
            assert mt5.tick_reads[name] >= 2
            # And it did not loop forever: exactly one re-fetch (2 reads).
            assert mt5.tick_reads[name] <= 2

    def test_snapshot_still_stale_when_tick_never_comes(self, journal):
        # A symbol that never yields a tick even after selection must still be
        # marked stale (fail-closed) — subscription must not mask a dead feed.
        class FakeMT5NeverTick(FakeMT5UnsubscribedTick):
            def symbol_info_tick(self, symbol):
                self._log("symbol_info_tick", symbol)
                return None

        mt5 = FakeMT5NeverTick(tick_delay_selects=False)
        gw = make_gateway(mt5, journal)
        try:
            snap = gw.snapshot(SYMBOLS)
        finally:
            gw.stop()

        # Selected (as required) but still stale — correct fail-closed result.
        assert set(mt5.select_calls) == set(SYMBOLS)
        for name in SYMBOLS:
            assert snap["symbols"][name]["stale"] is True
            assert snap["symbols"][name]["bid"] is None
