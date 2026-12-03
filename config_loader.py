"""Typed, validated loader for config.yaml.

Phase 0 scope is deliberately narrow: the LLM hallucination tolerances and the
tradable-symbol whitelist. Phase 1 extends the schema as new subsystems land.

Design rules:
  - Secrets NEVER live here. They come from the environment via config.py.
  - Invalid or missing values raise loudly. There are no silent defaults for
    anything the safety rules depend on.
  - The flat tradable list and the per-asset-class lists must agree. Two
    disagreeing sources of truth is a bug, so loading fails instead of picking
    one silently.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_CONFIG_PATH = Path(__file__).with_name("config.yaml")

# Asset classes that may appear in symbols.whitelist.
ASSET_CLASSES = ("forex", "metals_commodities", "crypto", "indices")


class StrictModel(BaseModel):
    """Base model that rejects unknown keys instead of ignoring them.

    A typo'd key such as `hallucination_tolerence` would otherwise be silently
    dropped and the caller would fall back to a default, which is exactly the
    class of failure this loader exists to prevent.
    """

    model_config = ConfigDict(extra="forbid")


class LlmTolerances(StrictModel):
    """Per-field tolerances for LLM hallucination detection.

    price / ema / atr / macd are relative fractions (0.002 == 0.2%).
    rsi_points is absolute, because a relative tolerance on a bounded 0-100
    oscillator is not meaningful.
    macd_abs_floor is an absolute floor in price units, so that near-zero MACD
    histograms do not make the relative test absurdly tight.
    """

    price: float = Field(gt=0, le=0.05)
    ema: float = Field(gt=0, le=0.05)
    atr: float = Field(gt=0, le=0.50)
    rsi_points: float = Field(gt=0, le=50)
    macd: float = Field(gt=0, le=5.0)
    macd_abs_floor: float = Field(ge=0)


class LlmSettings(StrictModel):
    hallucination_tolerances: LlmTolerances
    confidence_adjust_min: int = Field(default=-20, ge=-100, le=0)
    confidence_adjust_max: int = Field(default=0, ge=-100, le=0)
    timeout_seconds: int = Field(default=25, gt=0, le=300)
    max_retries: int = Field(default=0, ge=0, le=3)

    @model_validator(mode="after")
    def _adjust_bounds_ordered(self) -> "LlmSettings":
        if self.confidence_adjust_min > self.confidence_adjust_max:
            raise ValueError(
                "llm.confidence_adjust_min must be <= llm.confidence_adjust_max "
                f"(got {self.confidence_adjust_min} > {self.confidence_adjust_max})"
            )
        return self


class TradingSettings(StrictModel):
    """Flat authoritative whitelist of symbols the system may trade.

    The per-class mapping in symbols.whitelist is retained for UI grouping;
    load_config() verifies the two agree.
    """

    tradable_symbols: list[str] = Field(min_length=1)


class AssetClassPolicy(StrictModel):
    """Per-asset-class verification policy.

    `required` decides whether the class must yield a live, quotable symbol for
    verification to report a clean verdict. `allow_stale_feed` relaxes the
    quote-staleness threshold during VERIFICATION ONLY; it never affects the
    trading path, which refuses stale quotes unconditionally.
    """

    required: bool = True
    allow_stale_feed: bool = False
    max_tick_age_seconds: int = Field(default=60, gt=0, le=86400)


class DisplaySettings(StrictModel):
    """Presentation thresholds, in account currency unless noted.

    Kept in config so a magic number does not end up inlined in the HUD. The
    margin-level cut-off in particular is a correctness boundary: below it the
    percentage is meaningless and must render as N/A.
    """

    margin_level_na_below: float = Field(default=1.0, gt=0)
    margin_level_na_below_currency: str = Field(default="ACCOUNT")


class VerificationSettings(StrictModel):
    """How the demo verification script decides PASS vs INCOMPLETE."""

    asset_classes: dict[str, AssetClassPolicy] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _at_least_one_required(self) -> "VerificationSettings":
        if self.asset_classes and not any(
                p.required for p in self.asset_classes.values()):
            raise ValueError(
                "verification.asset_classes: at least one class must be "
                "required, otherwise no check can ever fail the verdict"
            )
        return self

    def is_required(self, asset_class: str) -> bool:
        """Default to required when a class is not configured.

        Failing closed matters: an unconfigured class must not silently become
        optional, or adding a new class would quietly stop being verified.
        """
        policy = self.asset_classes.get(asset_class)
        if policy is None:
            return True
        return policy.required

    def allows_stale_feed(self, asset_class: str) -> bool:
        policy = self.asset_classes.get(asset_class)
        return bool(policy and policy.allow_stale_feed)

    def max_tick_age(self, asset_class: str, default: int = 60) -> int:
        policy = self.asset_classes.get(asset_class)
        if policy is None:
            return default
        return policy.max_tick_age_seconds


class SymbolSettings(StrictModel):
    """``symbols`` section.

    whitelist is a mapping of asset class -> list of symbols, matching
    config.yaml. Explicit legacy-to-broker aliases and per-symbol spread
    overrides are accepted and preserved here.

    ``volumes`` holds per-symbol absolute lot-size ceilings used by the
    stage-1 signal writer. When a symbol is absent from ``volumes``, the
    engine falls back to ``volume_min * volume_cap_default_multiplier``
    (default 10x) at runtime from the broker's live tick spec.
    """

    whitelist: dict[str, list[str]]
    mapping: dict[str, str] = Field(default_factory=dict)
    overrides: dict[str, dict[str, float]] = Field(default_factory=dict)
    volumes: dict[str, float] = Field(default_factory=dict)
    volume_cap_default_multiplier: int = Field(default=10, ge=1, le=100)


class KronosSettings(StrictModel):
    """Advisory Kronos ML forecast settings (research block, never a gate).

    `enabled` is off until the paper scorecard
    (scripts/kronos_paper_eval.py) shows directional edge. When on, forecasts
    are journaled alongside signals; they never block an order by default.
    """

    enabled: bool = False
    endpoint: str = Field(default="http://127.0.0.1:8610")
    timeout_seconds: float = Field(default=60, gt=0, le=600)
    horizon_bars: int = Field(default=8, ge=1, le=120)
    sample_count: int = Field(default=8, ge=1, le=128)
    min_agreement: float = Field(default=0.6, ge=0, le=1)
    max_age_seconds: int = Field(default=600, ge=0)


class TimemachineSettings(StrictModel):
    """Time Machine (trader-timemachine port) settings.

    Advisory pre-approval reality check. Runs in PAPER mode before the
    Telegram approval message is sent. Fail-open: any error or timeout is
    journaled and the pipeline continues unchanged.
    """

    enabled: bool = False
    replays: int = Field(default=2000, ge=100, le=100000)
    seed: int = Field(default=19, ge=0)
    window: int = Field(default=2, ge=0, le=48)
    until: str = Field(default="23:45")
    timeout_seconds: float = Field(default=60, gt=0, le=600)
    show_in_telegram: bool = True


class LlmCrosscheckSettings(StrictModel):
    """Second-opinion LLM crosscheck settings.

    Advisory pre-approval check via Apinex. Fail-open: any error or timeout
    is journaled and the pipeline continues unchanged. Never authorizes.
    Gated by enabled=False by default.
    """

    enabled: bool = False
    model: str = "free/deepseek-v4.1-flash"
    timeout_seconds: float = Field(default=30, gt=0, le=600)
    max_total_tokens: int = Field(default=500000, ge=0)


class BrainSettings(StrictModel):
    """Explicit selection of the research strategy path."""

    mode: Literal["none", "shadow", "primary"] = "none"
    #: Per-agent weights (agent id "01".."08"). Missing agents default to 1.0.
    weights: dict[str, float] = Field(default_factory=dict)
    #: Minimum aggregate confidence in [0, 1] before a directional signal
    #: is emitted. Fail-safe: below this, the brain emits HOLD/no signal.
    min_confidence: float = Field(default=0.55, ge=0, le=1)
    #: Agents whose data source is unavailable are skipped; if every enabled
    #: agent is skipped, the brain emits no signal (never a trade).
    timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    #: Provider endpoints (optional). api_anything turns any website into an
    #: API for scraping public data (macro, fundamentals, news). anything_llm
    #: is a self-hosted LLM/RAG server used for interpretation tasks.
    api_anything_endpoint: str | None = Field(default=None)
    anything_llm_endpoint: str | None = Field(default=None)
    anything_llm_key: str | None = Field(default=None)


class AppConfig(StrictModel):
    llm: LlmSettings
    trading: TradingSettings
    symbols: SymbolSettings
    display: DisplaySettings = Field(default_factory=DisplaySettings)
    verification: VerificationSettings = Field(
        default_factory=VerificationSettings)
    kronos: KronosSettings = Field(default_factory=KronosSettings)
    timemachine: TimemachineSettings = Field(
        default_factory=TimemachineSettings)
    brain: BrainSettings = Field(default_factory=BrainSettings)

    @model_validator(mode="after")
    def _whitelists_agree(self) -> "AppConfig":
        flat = {s.upper() for s in self.trading.tradable_symbols}
        per_class: set[str] = set()
        for asset_class, syms in self.symbols.whitelist.items():
            if asset_class not in ASSET_CLASSES:
                raise ValueError(
                    f"symbols.whitelist has unknown asset class {asset_class!r}; "
                    f"expected one of {ASSET_CLASSES}"
                )
            per_class.update(s.upper() for s in syms)

        if not per_class:
            raise ValueError("symbols.whitelist must list at least one symbol")

        only_flat = flat - per_class
        only_classes = per_class - flat
        if only_flat or only_classes:
            raise ValueError(
                "trading.tradable_symbols and symbols.whitelist disagree. "
                f"Only in tradable_symbols: {sorted(only_flat)}. "
                f"Only in symbols.whitelist: {sorted(only_classes)}."
            )
        return self

    def is_tradable(self, symbol: str) -> bool:
        return symbol.upper() in {s.upper() for s in self.trading.tradable_symbols}


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"config.yaml not found at {path}. It is required; refusing to start "
            "with implicit defaults."
        )
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return raw


def _required(raw: dict[str, Any], key: str, path: Path) -> dict[str, Any]:
    value = raw.get(key)
    if value is None:
        raise ValueError(f"{path} is missing required section {key!r}")
    return value


def _flatten_symbols(whitelist: dict[str, list[str]]) -> list[str]:
    seen: list[str] = []
    for asset_class in ASSET_CLASSES:
        for sym in whitelist.get(asset_class, []):
            if sym not in seen:
                seen.append(sym)
    return seen


def load_config(path: Path | str | None = None) -> AppConfig:
    """Load and validate config.yaml.

    Raises FileNotFoundError / ValueError / pydantic.ValidationError on bad
    input. Callers are expected to let that propagate: a trading engine that
    starts on an unvalidated config is worse than one that refuses to start.
    """
    cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    raw = _read_yaml(cfg_path)

    symbols = _required(raw, "symbols", cfg_path)
    # Accept a config.yaml that predates trading.tradable_symbols by deriving
    # the flat list from the per-class whitelist, so the file stays the single
    # source of truth rather than requiring a duplicated list to be maintained.
    if not raw.get("trading", {}).get("tradable_symbols"):
        raw["trading"] = {
            **raw.get("trading", {}),
            "tradable_symbols": _flatten_symbols(_required(symbols, "whitelist", cfg_path)),
        }

    payload = {
        "llm": _required(raw, "llm", cfg_path),
        "trading": _required(raw, "trading", cfg_path),
        "symbols": symbols,
    }
    # display, verification and kronos are optional in the YAML; the models
    # supply documented defaults so a minimal config still validates.
    for optional in ("display", "verification", "kronos", "timemachine"):
        if isinstance(raw.get(optional), dict):
            payload[optional] = raw[optional]
    if "brain" in raw:
        payload["brain"] = raw["brain"]
    return AppConfig.model_validate(payload)