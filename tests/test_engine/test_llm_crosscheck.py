"""Regression tests for the Apinex provider and gated second-opinion crosscheck.

The crosscheck is advisory, fail-open, and non-authorizing:
  - never authorizes a trade;
  - any error/unavailable -> PASS (never blocks);
  - gated by llm_crosscheck.enabled (default False);
  - hard-cap on free-tier token budget (skip once exhausted, fail-open);
  - always writes an audit record (category llm_crosscheck).
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.keys import Keyring
from engine.llm_crosscheck import (
    DEFAULT_MAX_TOTAL_TOKENS,
    CrosscheckResult,
    reset_token_budget,
    run_crosscheck,
)
from engine.llm_providers import ApinexProvider
from engine.llm_router import PROVIDER_ORDER, ProviderRouter


class FakeResponse:
    def __init__(self, status=200, text="", json_body=None):
        self.status_code = status
        self.text = text
        self._json = json_body

    def json(self):
        if self._json is not None:
            return self._json
        return {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")


# ---------------------------------------------------------------------------
# ApinexProvider
# ---------------------------------------------------------------------------

def post_fn(status, text="", json_body=None):
    captured = {}

    def post(url, **kwargs):
        captured["json"] = kwargs.get("json")
        return FakeResponse(status, text, json_body)

    return post, captured


def test_apinex_provider_sends_validation_only_json_request():
    post, captured = post_fn(
        200,
        json_body={"choices": [{"message": {"content":
                                            json.dumps({"decision": "PASS",
                                                        "reason": "ok"})}}]})
    prov = ApinexProvider(keyring_=Keyring(env={"APINEX_API_KEY": "sk-test"}),
                          http_post=post)
    out = prov.validate_trade({"pair": "EURUSD"}, timeout=10)
    assert out["decision"] == "PASS"
    assert captured["json"]["model"] == "free/deepseek-v4.1-flash"
    assert captured["json"]["max_tokens"] == 2048
    assert captured["json"]["temperature"] == 0
    assert captured["json"]["response_format"] == {"type": "json_object"}


def test_apinex_billing_error_classified_as_funding():
    # Insufficient balance is a funding state, not a credential failure.
    post, _ = post_fn(402, text='{"error": "Insufficient balance"}')
    prov = ApinexProvider(keyring_=Keyring(env={"APINEX_API_KEY": "sk-test"}),
                          http_post=post)
    with pytest.raises(Exception) as exc:
        prov.validate_trade({"pair": "EURUSD"}, timeout=10)
    assert "funding" in str(exc.value)


def test_apinex_crosscheck_health_endpoint():
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return FakeResponse(200, json_body={"data": []})

    prov = ApinexProvider(keyring_=Keyring(env={"APINEX_API_KEY": "sk-test"}),
                          http_get=get)
    health = prov.check_health()
    assert health.healthy is True
    assert calls == ["https://api.apinex.bond/v1/models"]


# ---------------------------------------------------------------------------
# Router integration
# ---------------------------------------------------------------------------

def test_apinex_registered_in_router_order():
    assert "apinex" in PROVIDER_ORDER
    router = ProviderRouter()
    assert "apinex" in router.providers
    assert isinstance(router.providers["apinex"], ApinexProvider)


# ---------------------------------------------------------------------------
# Crosscheck module
# ---------------------------------------------------------------------------

def _cfg(enabled=True, model="free/deepseek-v4.1-flash",
         max_tokens=DEFAULT_MAX_TOTAL_TOKENS):
    return SimpleNamespace(
        enabled=enabled, model=model, timeout_seconds=10,
        max_total_tokens=max_tokens)


class FakeJournal:
    def __init__(self):
        self.events = []

    def log_event(self, category, message, *, severity="INFO", source="engine",
                  context=None):
        self.events.append({"category": category, "message": message,
                            "severity": severity, "source": source,
                            "context": context})
        return len(self.events)


class FakeProvider:
    def __init__(self, verdict="APPROVE", reason="solid"):
        self._verdict = verdict
        self._reason = reason
        self.max_tokens = 2048

    def _complete(self, system, payload, *, timeout):
        return {"verdict": self._verdict, "reason": self._reason}


class BoomProvider:
    max_tokens = 2048

    def _complete(self, system, payload, *, timeout):
        raise RuntimeError("boom")


@pytest.fixture(autouse=True)
def _hermetic_tracker(tmp_path, monkeypatch):
    """Route the agreement tracker to a temp file for every test."""
    import engine.llm_crosscheck as cc
    monkeypatch.setattr(cc, "DEFAULT_AGREEMENT_FILE", tmp_path / "agreement.json")


def test_crosscheck_disabled_by_default():
    reset_token_budget()
    cfg = _cfg(enabled=False)
    journal = FakeJournal()
    out = run_crosscheck(cfg, symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r", journal=journal)
    assert out.verdict == "SKIPPED"
    assert isinstance(out, CrosscheckResult)
    # disabled -> no audit event
    assert journal.events == []


def test_crosscheck_approve_maps_to_pass():
    reset_token_budget()
    out = run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=FakeProvider(verdict="APPROVE"))
    assert out.verdict == "PASS"
    assert out.raw_verdict == "APPROVE"
    assert out.capped is False


def test_crosscheck_reject_maps_to_reject_advisory():
    reset_token_budget()
    journal = FakeJournal()
    out = run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=FakeProvider(verdict="REJECT",
                                               reason="bad rr"),
                         journal=journal)
    assert out.verdict == "REJECT"
    assert "bad rr" in out.reason
    # audit written
    assert journal.events[0]["category"] == "llm_crosscheck"
    assert journal.events[0]["context"]["verdict"] == "REJECT"
    assert journal.events[0]["context"]["approved"] is False


def test_crosscheck_fail_open_on_provider_error():
    reset_token_budget()
    journal = FakeJournal()
    out = run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=BoomProvider(), journal=journal)
    assert out.verdict == "PASS"      # never blocks
    assert "fail-open" in out.reason
    assert journal.events[0]["context"]["raw_verdict"] == "ERROR"


def test_crosscheck_hard_cap_skips_and_fails_open():
    reset_token_budget()
    journal = FakeJournal()
    cfg = _cfg(max_tokens=10)   # tiny budget
    # first call consumes 2048 (over budget) -> capped
    out = run_crosscheck(cfg, symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=FakeProvider(), journal=journal)
    assert out.verdict == "SKIPPED"
    assert out.capped is True
    assert "budget" in out.reason.lower()
    assert journal.events[0]["context"]["capped"] is True


def test_crosscheck_unrecognized_verdict_fails_open():
    reset_token_budget()
    out = run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=FakeProvider(verdict="MAYBE"))
    assert out.verdict == "PASS"
    assert "unrecognized" in out.reason.lower()


# ---------------------------------------------------------------------------
# Policy categorization + alert severity + agreement tracker
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("reason,category", [
    ("risk-reward is poor at 1:2", "RR"),
    ("risk/reward poor", "RR"),
    ("fibonacci OTE missing", "OTE"),
    ("no OTE confluence", "OTE"),
    ("looks like chasing momentum", "CHASE"),
    ("illogical levels", "LEVEL"),
    ("anything else", "OTHER"),
    ("", "OTHER"),
])
def test_categorize_reject(reason, category):
    from engine.llm_crosscheck import categorize_reject
    assert categorize_reject(reason) == category


def test_crosscheck_reject_rr_alerts_warning():
    reset_token_budget()
    journal = FakeJournal()
    out = run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=FakeProvider(verdict="REJECT",
                                               reason="risk-reward poor 1:1.5"),
                         journal=journal)
    assert out.verdict == "REJECT"
    assert out.category == "RR"
    assert journal.events[0]["severity"] == "WARNING"
    assert journal.events[0]["context"]["category"] == "RR"


def test_crosscheck_reject_non_alert_is_info():
    reset_token_budget()
    journal = FakeJournal()
    out = run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                         sl=1.09, tp=1.12, reason="r",
                         provider=FakeProvider(verdict="REJECT",
                                               reason="illogical levels"),
                         journal=journal)
    assert out.verdict == "REJECT"
    assert out.category == "LEVEL"
    assert journal.events[0]["severity"] == "INFO"


def test_agreement_tracker_records_and_summarizes(tmp_path):
    from engine.llm_crosscheck import agreement_summary
    reset_token_budget()
    trk_path = tmp_path / "agreement.json"
    # two PASS rows into the custom tracker path
    for _ in range(2):
        run_crosscheck(_cfg(), symbol="EURUSD", side="LONG", entry=1.1,
                       sl=1.09, tp=1.12, reason="r",
                       provider=FakeProvider(verdict="APPROVE"),
                       journal=FakeJournal(), tracker_path=trk_path)
    # one REJECT(RR) row, with a DeepSeek verdict attached
    run_crosscheck(_cfg(), symbol="USDJPY", side="LONG", entry=160.8,
                   sl=160.7, tp=161.0, reason="r",
                   provider=FakeProvider(verdict="REJECT",
                                         reason="risk-reward poor"),
                   journal=FakeJournal(), tracker_path=trk_path,
                   deepseek_verdict="PASS")
    summary = agreement_summary(path=trk_path)
    assert summary["total"] == 3
    assert summary["apinex_pass"] == 2
    assert summary["apinex_reject"] == 1
    assert summary["categories"].get("RR") == 1
    assert summary["deepseek_compared"] == 1
    assert summary["deepseek_agreed"] == 0
