from __future__ import annotations

import json

import pytest
import requests

from engine.keys import KeyNotConfigured, Keyring
from engine.llm_providers import (
    AgentRouterProvider,
    DeepSeekProvider,
    GroqProvider,
    OpenRouterProvider,
)
from engine.llm_router import Gate4Validator, PROVIDER_ORDER, ProviderRouter
from engine.llm_telemetry import LLMTelemetry
from engine.llm_types import (
    AllProvidersUnavailable,
    Gate4Decision,
    Gate4Request,
    ProviderIntegrationRequired,
    ProviderRequestFailed,
    ProviderRequestTimeout,
    ProviderResponseInvalid,
    parse_gate4_response,
)


REQUEST = Gate4Request(
    pair="EURUSD",
    timeframe="M15",
    direction="BUY",
    entry=1.1,
    sl=1.09,
    tp=1.12,
    confidence=80,
)


class FakeProvider:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def validate_trade(self, payload, *, timeout):
        self.calls.append((payload, timeout))
        if self.error is not None:
            raise self.error
        return self.response

    def analyze_trade_journal(self, payload, *, timeout):
        if self.error is not None:
            raise self.error
        return {"summary": "observed patterns only"}

    def analyze_rejected_candidate(self, payload, *, timeout):
        if self.error is not None:
            raise self.error
        return {"summary": "research only"}


class FakeHTTPResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body if body is not None else {}

    def json(self):
        return self.body


def completion_response(content):
    return FakeHTTPResponse(body={
        "choices": [{"message": {"content": json.dumps(content)}}],
    })


@pytest.mark.parametrize("decision", ["BUY", "SELL", "EXECUTE", "LONG", "SHORT"])
def test_gate_rejects_authorizing_or_directional_responses(decision):
    with pytest.raises(ProviderResponseInvalid):
        parse_gate4_response({"decision": decision, "reason": "not permitted"})


@pytest.mark.parametrize("decision", ["BUY", "SELL", "EXECUTE"])
def test_router_returns_reject_for_forbidden_model_decision(decision):
    invalid = FakeProvider({"decision": decision, "reason": "not allowed"})
    later = FakeProvider({"decision": "PASS", "reason": "No issue identified"})
    router = ProviderRouter(
        {"deepseek": invalid, "agentrouter": later},
        retries=0,
        telemetry=LLMTelemetry(),
    )
    result = router.validate_trade(REQUEST)
    assert result.decision is Gate4Decision.REJECT
    assert result.reason == "Invalid Gate-4 response"
    assert later.calls == []


def test_gate_rejects_direction_and_confidence_output_fields():
    for extra in ({"direction": "SELL"}, {"confidence": 100}):
        with pytest.raises(ProviderResponseInvalid):
            parse_gate4_response({
                "decision": "PASS",
                "reason": "No exceptional risk identified",
                **extra,
            })


def test_gate_only_reduces_confidence_and_has_no_direction_output():
    provider = FakeProvider({
        "decision": "REDUCE_CONFIDENCE",
        "reduction": 15,
        "reason": "High impact event nearby",
    })
    telemetry = LLMTelemetry()
    result, adjusted = Gate4Validator(ProviderRouter(
        {"deepseek": provider}, retries=0, telemetry=telemetry,
    )).validate(REQUEST)
    assert result.decision is Gate4Decision.REDUCE_CONFIDENCE
    assert adjusted == 65
    assert not hasattr(result, "direction")
    assert provider.calls[0][1] == 10.0
    assert provider.calls[0][0]["direction"] == "BUY"


def test_router_retries_then_fails_over_and_logs_telemetry(caplog):
    deepseek = FakeProvider(error=ConnectionError("offline"))
    agentrouter = FakeProvider({"decision": "PASS", "reason": "No issue found"})
    telemetry = LLMTelemetry()
    router = ProviderRouter(
        {"deepseek": deepseek, "agentrouter": agentrouter},
        retries=2,
        telemetry=telemetry,
    )
    with caplog.at_level("WARNING"):
        result = router.validate_trade(REQUEST)

    assert result.decision is Gate4Decision.PASS
    assert len(deepseek.calls) == 3
    assert len(agentrouter.calls) == 1
    assert any("deepseek -> agentrouter" in record.message for record in caplog.records)
    assert telemetry.snapshot()["llm_validation_requests"] == 1
    assert telemetry.snapshot()["provider_failures"] == 3
    assert telemetry.snapshot()["provider_fallbacks"] == 1
    assert telemetry.snapshot()["llm_validation_pass"] == 1


def test_all_providers_offline_bypasses_only_validation_explicitly():
    telemetry = LLMTelemetry()
    router = ProviderRouter(
        {name: FakeProvider(error=TimeoutError()) for name in
         ("deepseek", "agentrouter", "openrouter", "groq")},
        retries=0,
        telemetry=telemetry,
    )
    result = router.validate_trade(REQUEST)
    assert result.decision is Gate4Decision.PASS
    assert result.bypassed is True
    assert result.provider == "none"
    assert telemetry.snapshot()["llm_validation_pass"] == 0
    assert telemetry.snapshot()["llm_validation_requests"] == 1


def test_deepseek_402_fails_over_to_apinex_first():
    """DeepSeek is the primary; when it returns 402 (billing exhausted), the
    router must fail over to Apinex (the next configured provider) rather
    than falling through to a bypass. Mirrors Vector's live 402 behavior."""
    from engine.llm_providers import ProviderRequestFailed
    deepseek = FakeProvider(error=ProviderRequestFailed("deepseek returned HTTP 402"))
    apinex = FakeProvider({"decision": "PASS", "reason": "No issue found"})
    telemetry = LLMTelemetry()
    router = ProviderRouter(
        {"deepseek": deepseek, "apinex": apinex},
        retries=0,
        telemetry=telemetry,
    )
    result = router.validate_trade(REQUEST)
    assert result.decision is Gate4Decision.PASS
    assert result.provider == "apinex"
    assert len(deepseek.calls) == 1
    assert len(apinex.calls) == 1
    assert result.bypassed is False


def test_default_router_uses_requested_provider_order():
    assert tuple(ProviderRouter().providers) == PROVIDER_ORDER


def test_telemetry_json_diagnostics_matches_counter_snapshot():
    telemetry = LLMTelemetry()
    telemetry.increment("llm_validation_requests")
    assert json.loads(telemetry.json_diagnostics()) == telemetry.snapshot()


def test_all_providers_offline_does_not_create_analytics_success():
    router = ProviderRouter(
        {"deepseek": FakeProvider(error=TimeoutError())}, retries=0)
    with pytest.raises(AllProvidersUnavailable):
        router.analyze_trade_journal({"trades": []})


@pytest.mark.parametrize(
    "provider_type,provider_name,url,model,token_field,expected_tokens",
    [
        (DeepSeekProvider, "deepseek",
         "https://api.deepseek.com/chat/completions",
         "deepseek-flash", "max_tokens", 1500),
        (OpenRouterProvider, "openrouter",
         "https://openrouter.ai/api/v1/chat/completions",
         "openai/gpt-5.2", "max_tokens", 300),
        (GroqProvider, "groq",
         "https://api.groq.com/openai/v1/chat/completions",
         "openai/gpt-oss-20b", "max_completion_tokens", 300),
    ],
)
def test_provider_clients_send_validation_only_json_requests(
    provider_type, provider_name, url, model, token_field, expected_tokens
):
    calls = []

    def post(request_url, **kwargs):
        calls.append((request_url, kwargs))
        return completion_response({
            "decision": "REDUCE_CONFIDENCE",
            "reduction": 10,
            "reason": "Elevated event risk",
        })

    api_key = "synthetic"
    provider = provider_type(
        keyring_=Keyring(env={f"{provider_name.upper()}_API_KEY": api_key}),
        http_post=post,
    )
    result = provider.validate_trade(REQUEST.to_payload(), timeout=7)

    assert result["decision"] == "REDUCE_CONFIDENCE"
    assert len(calls) == 1
    actual_url, request = calls[0]
    assert actual_url == url
    assert request["headers"] == {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    assert request["timeout"] == 7
    assert request["json"]["model"] == model
    assert request["json"]["response_format"] == {"type": "json_object"}
    assert request["json"][token_field] == expected_tokens
    assert "tools" not in request["json"]
    assert "order" not in request["json"]


def test_provider_client_surfaces_missing_key_without_network_call():
    provider = DeepSeekProvider(
        keyring_=Keyring(env={}),
        http_post=lambda *args, **kwargs: pytest.fail("must not make a request"),
    )
    with pytest.raises(KeyNotConfigured):
        provider.validate_trade(REQUEST.to_payload(), timeout=10)


def test_provider_client_rejects_non_json_completion_content():
    provider = DeepSeekProvider(
        keyring_=Keyring(env={"DEEPSEEK_API_KEY": "test-key"}),
        http_post=lambda *args, **kwargs: FakeHTTPResponse(body={
            "choices": [{"message": {"content": "not json"}}],
        }),
    )
    with pytest.raises(ProviderResponseInvalid):
        provider.validate_trade(REQUEST.to_payload(), timeout=10)


def test_provider_http_failures_are_sanitized_and_timeouts_are_typed():
    failed = DeepSeekProvider(
        keyring_=Keyring(env={"DEEPSEEK_API_KEY": "test-key"}),
        http_post=lambda *args, **kwargs: FakeHTTPResponse(
            status_code=429, body={"error": "must not appear in exception"},
        ),
    )
    with pytest.raises(ProviderRequestFailed) as error:
        failed.validate_trade(REQUEST.to_payload(), timeout=10)
    assert str(error.value) == "deepseek returned HTTP 429"

    timed_out = DeepSeekProvider(
        keyring_=Keyring(env={"DEEPSEEK_API_KEY": "test-key"}),
        http_post=lambda *args, **kwargs: (_ for _ in ()).throw(requests.Timeout()),
    )
    with pytest.raises(ProviderRequestTimeout):
        timed_out.validate_trade(REQUEST.to_payload(), timeout=10)


def test_provider_timeouts_retry_and_fail_over_through_router():
    attempts = []

    def post(*args, **kwargs):
        attempts.append(kwargs["timeout"])
        raise requests.Timeout()

    deepseek = DeepSeekProvider(
        keyring_=Keyring(env={"DEEPSEEK_API_KEY": "test-key"}),
        http_post=post,
    )
    fallback = FakeProvider({"decision": "PASS", "reason": "No issue found"})
    router = ProviderRouter(
        {"deepseek": deepseek, "agentrouter": fallback},
        retries=2,
        sleeper=lambda _: None,
    )

    result = router.validate_trade(REQUEST)

    assert result.decision is Gate4Decision.PASS
    assert attempts == [10.0, 10.0, 10.0]
    assert len(fallback.calls) == 1


def test_provider_output_with_trade_direction_is_rejected_by_gate4():
    provider = DeepSeekProvider(
        keyring_=Keyring(env={"DEEPSEEK_API_KEY": "test-key"}),
        http_post=lambda *args, **kwargs: completion_response({
            "decision": "BUY",
            "reason": "looks good",
        }),
    )
    router = ProviderRouter({"deepseek": provider}, retries=0)

    result = router.validate_trade(REQUEST)

    assert result.decision is Gate4Decision.REJECT
    assert result.reason == "Invalid Gate-4 response"


@pytest.mark.parametrize(
    "provider_type,provider_name,url",
    [
        (DeepSeekProvider, "deepseek", "https://api.deepseek.com/models"),
        (OpenRouterProvider, "openrouter", "https://openrouter.ai/api/v1/key"),
        (GroqProvider, "groq", "https://api.groq.com/openai/v1/models"),
        (AgentRouterProvider, "agentrouter", "https://api.agentrouter.to/v1/me"),
    ],
)
def test_provider_health_checks_use_documented_read_only_endpoints(
    provider_type, provider_name, url
):
    calls = []

    def get(request_url, **kwargs):
        calls.append((request_url, kwargs))
        return FakeHTTPResponse(status_code=200, body={"private": "not exposed"})

    api_key = "synthetic"
    provider = provider_type(
        keyring_=Keyring(env={f"{provider_name.upper()}_API_KEY": api_key}),
        http_get=get,
    )
    health = provider.check_health(timeout=4)

    assert health.provider == provider_name
    assert health.healthy is True
    assert health.status_code == 200
    assert health.error_type is None
    assert len(calls) == 1
    assert calls[0][0] == url
    assert calls[0][1]["timeout"] == 4
    assert calls[0][1]["headers"]["Authorization"] == f"Bearer {api_key}"
    assert "private" not in repr(health)


def test_provider_health_failures_are_reported_without_response_bodies():
    provider = OpenRouterProvider(
        keyring_=Keyring(env={"OPENROUTER_API_KEY": "test-key"}),
        http_get=lambda *args, **kwargs: FakeHTTPResponse(
            status_code=401, body={"error": "private body"},
        ),
    )

    health = provider.check_health(timeout=3)

    assert health.healthy is False
    assert health.status_code == 401
    assert health.error_type == "HTTPError"
    assert "private body" not in repr(health)


def test_provider_health_timeout_returns_explicit_unhealthy_status():
    provider = GroqProvider(
        keyring_=Keyring(env={"GROQ_API_KEY": "test-key"}),
        http_get=lambda *args, **kwargs: (_ for _ in ()).throw(requests.Timeout()),
    )

    health = provider.check_health(timeout=3)

    assert health.healthy is False
    assert health.status_code is None
    assert health.error_type == "Timeout"


def test_agentrouter_validation_does_not_invoke_arbitrary_paid_tools():
    calls = []
    provider = AgentRouterProvider(
        keyring_=Keyring(env={"AGENTROUTER_API_KEY": "test-key"}),
        http_get=lambda request_url, **kwargs: calls.append(request_url)
        or FakeHTTPResponse(),
    )

    with pytest.raises(ProviderIntegrationRequired):
        provider.validate_trade(REQUEST.to_payload(), timeout=10)

    assert calls == []


def test_gate_does_not_accept_action_terms_in_reason():
    with pytest.raises(ProviderResponseInvalid):
        parse_gate4_response({"decision": "PASS", "reason": "execute the idea"})
