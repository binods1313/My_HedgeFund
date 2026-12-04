"""Tests for the preflight ritual module (ported from Vector's ee51938)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.preflight import network_preflight, verify_account_identity


class FakeBroker:
    def __init__(self, login=None, server=None, raiser=None):
        self._login = login
        self._server = server
        self._raiser = raiser

    def account_info(self):
        if self._raiser is not None:
            raise self._raiser
        return SimpleNamespace(login=self._login, server=self._server,
                               currency="USD")


class FakeJournal:
    def __init__(self):
        self.events = []

    def log_event(self, category, message, *, severity="INFO", source="engine",
                  context=None):
        self.events.append({"category": category, "message": message,
                            "severity": severity, "source": source,
                            "context": context})
        return len(self.events)


def test_identity_ok_when_matches():
    j = FakeJournal()
    ok, reason = verify_account_identity(FakeBroker(login=5057151780,
                                                    server="MetaQuotes-Demo"),
                                         5057151780, "MetaQuotes-Demo", j)
    assert ok is True
    assert "OK" in reason
    assert j.events[-1]["category"] == "preflight_account"
    assert j.events[-1]["severity"] == "INFO"


def test_identity_mismatch_reports_and_critical():
    j = FakeJournal()
    ok, reason = verify_account_identity(FakeBroker(login=116303049,
                                                    server="MetaQuotes-Demo"),
                                         5057151780, "MetaQuotes-Demo", j)
    assert ok is False
    assert "mismatch" in reason.lower()
    assert "***780" in reason       # masked tail of 5057151780
    assert "**049" in reason        # masked tail of 116303049
    assert j.events[-1]["severity"] == "CRITICAL"


def test_identity_mismatch_on_server_only():
    j = FakeJournal()
    ok, _ = verify_account_identity(FakeBroker(login=5057151780,
                                               server="NotTheServer"),
                                     5057151780, "MetaQuotes-Demo", j)
    assert ok is False


def test_identity_account_info_failure_blocks():
    j = FakeJournal()
    ok, reason = verify_account_identity(FakeBroker(raiser=RuntimeError("boom")),
                                         5057151780, "MetaQuotes-Demo", j)
    assert ok is False
    assert "account_info failed" in reason
    assert j.events[-1]["severity"] == "CRITICAL"


def test_identity_no_anchor_is_ok():
    ok, reason = verify_account_identity(FakeBroker(login=5057151780,
                                                    server="MetaQuotes-Demo"),
                                         None, None)
    assert ok is True
    assert "no configured account anchor" in reason


def test_network_preflight_journals_results():
    j = FakeJournal()
    checks = {
        "deepseek": lambda: (False, "HTTP 402"),
        "apinex": lambda: (True, "HTTP 200"),
    }
    results = network_preflight(checks, j, phase="boot")
    assert results == {"deepseek": False, "apinex": True}
    cats = [e["category"] for e in j.events]
    assert cats.count("preflight_network") == 2
    sevs = [e["severity"] for e in j.events]
    assert sevs == ["WARNING", "INFO"]


def test_network_preflight_fail_open_on_check_exception():
    def boom():
        raise RuntimeError("nope")
    results = network_preflight({"x": boom})
    assert results == {"x": False}
