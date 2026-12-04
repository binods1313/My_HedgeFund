"""Provider failover and the non-authorizing Gate-4 validation facade."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from typing import Callable

from engine.llm_providers import (
    AgentRouterProvider,
    ApinexProvider,
    DeepSeekProvider,
    GroqProvider,
    LLMProvider,
    OpenRouterProvider,
)
from engine.llm_telemetry import DEFAULT_TELEMETRY, LLMTelemetry
from engine.llm_types import (
    AllProvidersUnavailable,
    Gate4Decision,
    Gate4Request,
    Gate4Result,
    ProviderResponseInvalid,
    parse_gate4_response,
    validate_analytics_object,
)

logger = logging.getLogger(__name__)
PROVIDER_ORDER = ("deepseek", "apinex", "agentrouter", "openrouter", "groq")
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_RETRIES = 2


class ProviderRouter:
    """Routes requests in order, retrying each provider before failover."""

    def __init__(
        self,
        providers: Mapping[str, LLMProvider] | None = None,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        retries: int = DEFAULT_RETRIES,
        telemetry: LLMTelemetry | None = None,
        logger_: logging.Logger | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        if (isinstance(timeout_seconds, bool)
                or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(float(timeout_seconds))
                or timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be a positive finite number")
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise ValueError("retries must be a non-negative integer")
        configured = providers if providers is not None else {
            "deepseek": DeepSeekProvider(),
            "apinex": ApinexProvider(),
            "agentrouter": AgentRouterProvider(),
            "openrouter": OpenRouterProvider(),
            "groq": GroqProvider(),
        }
        unknown = set(configured) - set(PROVIDER_ORDER)
        if unknown:
            raise ValueError(f"unsupported LLM provider(s): {sorted(unknown)}")
        self.providers = {name: configured[name] for name in PROVIDER_ORDER
                          if name in configured}
        self.timeout_seconds = float(timeout_seconds)
        self.retries = retries
        self.telemetry = telemetry or DEFAULT_TELEMETRY
        self.logger = logger_ or logger
        self._sleep = sleeper or (lambda seconds: None)

    def validate_trade(self, request: Gate4Request) -> Gate4Result:
        self.telemetry.increment("llm_validation_requests")
        providers = list(self.providers.items())
        for index, (name, provider) in enumerate(providers):
            for attempt in range(self.retries + 1):
                try:
                    raw = provider.validate_trade(
                        request.to_payload(), timeout=self.timeout_seconds)
                except Exception as exc:   # provider failures must trigger failover
                    self._failed(name, exc)
                    if attempt < self.retries:
                        self._sleep(0.1 * (attempt + 1))
                    continue
                try:
                    result = parse_gate4_response(raw, provider=name)
                except ProviderResponseInvalid:
                    self.telemetry.increment("provider_failures")
                    self.logger.warning(
                        "LLM provider %s returned an invalid Gate-4 response", name)
                    result = Gate4Result(
                        decision=Gate4Decision.REJECT,
                        reason="Invalid Gate-4 response",
                        provider=name,
                    )
                    self._record_validation(result)
                    return result
                except Exception as exc:   # provider failures must trigger failover
                    self._failed(name, exc)
                    if attempt < self.retries:
                        self._sleep(0.1 * (attempt + 1))
                    continue
                self._record_validation(result)
                return result
            if index + 1 < len(providers):
                self._switch(name, providers[index + 1][0])
        # Explicit bypass means the deterministic pre-LLM flow continues;
        # it is not reported as a model PASS or an authorization.
        return Gate4Result(
            decision=Gate4Decision.PASS,
            reason="Validation bypassed: all providers unavailable",
            provider="none",
            bypassed=True,
        )

    def analyze_trade_journal(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._analyze("analyze_trade_journal", payload)

    def analyze_rejected_candidate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._analyze("analyze_rejected_candidate", payload)

    def _analyze(self, operation: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        providers = list(self.providers.items())
        for index, (name, provider) in enumerate(providers):
            for attempt in range(self.retries + 1):
                try:
                    method = getattr(provider, operation)
                    raw = method(payload, timeout=self.timeout_seconds)
                    return validate_analytics_object(raw)
                except Exception as exc:  # noqa: BLE001 - attempt next configured provider
                    self._failed(name, exc)
                    if attempt < self.retries:
                        self._sleep(0.1 * (attempt + 1))
            if index + 1 < len(providers):
                self._switch(name, providers[index + 1][0])
        raise AllProvidersUnavailable(
            f"all providers failed operation {operation}; no report was generated")

    def _failed(self, provider: str, exc: Exception) -> None:
        self.telemetry.increment("provider_failures")
        self.logger.warning(
            "LLM provider %s failed (%s)", provider, type(exc).__name__)

    def _record_validation(self, result: Gate4Result) -> None:
        if result.decision is Gate4Decision.PASS:
            self.telemetry.increment("llm_validation_pass")
        elif result.decision is Gate4Decision.REJECT:
            self.telemetry.increment("llm_validation_reject")
        else:
            self.telemetry.increment("llm_validation_reduce")

    def _switch(self, previous: str, current: str) -> None:
        self.telemetry.increment("provider_fallbacks")
        self.logger.warning(
            "LLM provider switch: %s -> %s", previous, current)


class Gate4Validator:
    """Apply provider validation without authorizing or changing direction."""

    def __init__(self, router: ProviderRouter) -> None:
        self.router = router

    def validate(self, request: Gate4Request) -> tuple[Gate4Result, float]:
        result = self.router.validate_trade(request)
        adjusted = result.confidence_after(request.confidence)
        if adjusted > request.confidence:
            raise AssertionError("Gate-4 confidence invariant violated")
        return result, adjusted
