"""Typed, immutable configuration for the Market Regime Detector.

Every value is an unvalidated research hypothesis, never a proven constant. There is no field
that can relax or bypass the data-quality gates: those are not configurable.
"""

import hashlib
import json
from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum, unique
from pathlib import Path
from typing import Annotated, Any, Final, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from tradingbot.domain import ExactDecimal
from tradingbot.regime.exceptions import RegimeConfigError

REGIME_MODEL_VERSION: Final[str] = "regime-rules-v1"
"""Version of the rule logic. Bump whenever classification behavior changes."""

_Period = Annotated[int, Field(strict=True, ge=2, le=1000)]
_ShortPeriod = Annotated[int, Field(strict=True, ge=1, le=1000)]
_Lookback = Annotated[int, Field(strict=True, ge=1, le=1000)]

_ZERO: Final[Decimal] = Decimal(0)
_ONE: Final[Decimal] = Decimal(1)
_HUNDRED: Final[Decimal] = Decimal(100)
_MAX_EXPANSION_RATIO: Final[Decimal] = Decimal(10)
_MAX_MIN_HISTORY: Final[int] = 5000


@unique
class RuleGroup(StrEnum):
    """Rule groups whose relative order forms the classification precedence.

    `TREND` covers both UPTREND and DOWNTREND (they are mutually exclusive by construction).
    """

    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    EXPANSION = "EXPANSION"
    TREND = "TREND"
    RANGE = "RANGE"


DEFAULT_PRECEDENCE: Final[tuple[RuleGroup, ...]] = (
    RuleGroup.HIGH_VOLATILITY,
    RuleGroup.EXPANSION,
    RuleGroup.TREND,
    RuleGroup.RANGE,
)


def _require_range(
    name: str,
    value: Decimal,
    low: Decimal,
    high: Decimal,
    *,
    low_inclusive: bool,
    high_inclusive: bool,
) -> None:
    below = value < low if low_inclusive else value <= low
    above = value > high if high_inclusive else value >= high
    if below or above:
        left = "[" if low_inclusive else "("
        right = "]" if high_inclusive else ")"
        raise ValueError(f"{name} must be within {left}{low}, {high}{right}, got {value}.")


class RegimeConfig(BaseModel):
    """Thresholds and windows for deterministic regime classification.

    Indicator windows
      - `ema_fast_period` < `ema_mid_period` < `ema_slow_period` (default 20 / 50 / 200).
      - `adx_period`, `atr_period` feed the Stage 3 ADX and ATR.
      - `slope_lookback` (k): `slow_slope = (EMA_t - EMA_{t-k}) / EMA_{t-k}` on the slow EMA.
      - `baseline_lookback` (B): the volatility baseline is the mean of `ATR/close` over the B
        candles strictly before the latest one.
      - `min_history_candles`: fewer candles than this always yields UNKNOWN. It must cover
        the indicator warm-up and also allow the slow EMA to converge from its SMA seed.

    Threshold semantics (all comparisons are inclusive)
      - trend: `adx >= trend_adx_threshold` and `|slow_slope| >= min_trend_slope`;
      - range: `adx <= range_adx_max`, `|slow_slope| <= flat_slope_max`,
        `|ema_fast - ema_slow| / close <= max_ema_spread`;
      - volatility: HIGH when `atr_fraction >= high_volatility_atr_fraction`; EXPANDING when
        `atr_fraction >= expansion_ratio * baseline` (and `atr_fraction > 0`).

    `precedence` is the order in which rule groups are tried; the first that matches decides
    the regime. UNKNOWN is always the final fail-safe.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    ema_fast_period: _Period = 20
    ema_mid_period: _Period = 50
    ema_slow_period: _Period = 200
    adx_period: _Period = 14
    atr_period: _ShortPeriod = 14
    slope_lookback: _Lookback = 20
    baseline_lookback: _Period = 50
    min_history_candles: Annotated[int, Field(strict=True, ge=2, le=_MAX_MIN_HISTORY)] = 400

    trend_adx_threshold: ExactDecimal = Decimal(25)
    min_trend_slope: ExactDecimal = Decimal("0.002")
    range_adx_max: ExactDecimal = Decimal(20)
    flat_slope_max: ExactDecimal = Decimal("0.0005")
    max_ema_spread: ExactDecimal = Decimal("0.01")

    expansion_ratio: ExactDecimal = Decimal("1.5")
    high_volatility_atr_fraction: ExactDecimal = Decimal("0.03")

    precedence: tuple[RuleGroup, ...] = DEFAULT_PRECEDENCE

    @property
    def required_candles(self) -> int:
        """Minimum candles for every required indicator and window to be available."""
        return max(
            self.ema_slow_period + self.slope_lookback,
            2 * self.adx_period,
            self.atr_period + 1 + self.baseline_lookback,
        )

    @model_validator(mode="after")
    def _validate_consistency(self) -> Self:
        if not self.ema_fast_period < self.ema_mid_period < self.ema_slow_period:
            raise ValueError("EMA periods must satisfy fast < mid < slow.")
        _require_range(
            "trend_adx_threshold",
            self.trend_adx_threshold,
            _ZERO,
            _HUNDRED,
            low_inclusive=False,
            high_inclusive=False,
        )
        _require_range(
            "range_adx_max",
            self.range_adx_max,
            _ZERO,
            _HUNDRED,
            low_inclusive=True,
            high_inclusive=False,
        )
        if self.range_adx_max >= self.trend_adx_threshold:
            raise ValueError(
                "range_adx_max must be strictly below trend_adx_threshold so TREND and RANGE "
                "cannot both match."
            )
        _require_range(
            "min_trend_slope",
            self.min_trend_slope,
            _ZERO,
            _ONE,
            low_inclusive=False,
            high_inclusive=True,
        )
        _require_range(
            "flat_slope_max",
            self.flat_slope_max,
            _ZERO,
            _ONE,
            low_inclusive=True,
            high_inclusive=True,
        )
        if self.flat_slope_max >= self.min_trend_slope:
            raise ValueError("flat_slope_max must be strictly below min_trend_slope.")
        _require_range(
            "max_ema_spread",
            self.max_ema_spread,
            _ZERO,
            _ONE,
            low_inclusive=False,
            high_inclusive=True,
        )
        _require_range(
            "expansion_ratio",
            self.expansion_ratio,
            _ONE,
            _MAX_EXPANSION_RATIO,
            low_inclusive=False,
            high_inclusive=True,
        )
        _require_range(
            "high_volatility_atr_fraction",
            self.high_volatility_atr_fraction,
            _ZERO,
            _ONE,
            low_inclusive=False,
            high_inclusive=True,
        )
        if self.min_history_candles < self.required_candles:
            raise ValueError(
                f"min_history_candles ({self.min_history_candles}) is below the "
                f"{self.required_candles} candles required by the configured indicators."
            )
        if sorted(self.precedence) != sorted(RuleGroup):
            raise ValueError("precedence must list each rule group exactly once.")
        if self.precedence.index(RuleGroup.RANGE) < self.precedence.index(RuleGroup.TREND):
            raise ValueError("precedence must evaluate TREND before RANGE.")
        return self

    def fingerprint(self) -> str:
        """SHA-256 over a canonical JSON form of this configuration plus the model version.

        Numerically equal decimals (for example `0.0020` and `0.002`) hash identically.
        """
        canonical: dict[str, Any] = {"model_version": REGIME_MODEL_VERSION}
        for name, value in self.model_dump().items():
            if isinstance(value, Decimal):
                canonical[name] = format(value.normalize(), "f")
            elif isinstance(value, tuple):
                canonical[name] = [str(item) for item in value]
            else:
                canonical[name] = value
        encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _summarize(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def load_regime_config(config_file: Path | str) -> RegimeConfig:
    """Load a `RegimeConfig` from YAML with a single top-level `regime:` mapping.

    Unknown keys (including anything credential-like) are rejected. Decimal thresholds
    should be quoted strings to avoid YAML float parsing.
    """
    file_path = Path(config_file)
    try:
        parsed: object = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        raise RegimeConfigError(f"Failed to read regime config {file_path}: {exc}") from exc
    if not isinstance(parsed, Mapping) or set(parsed) != {"regime"}:
        raise RegimeConfigError(
            f"Regime config {file_path} must contain only a top-level 'regime' mapping."
        )
    section: object = parsed["regime"]
    if not isinstance(section, Mapping):
        raise RegimeConfigError(f"'regime' in {file_path} must be a mapping.")
    data: dict[str, Any] = {str(key): value for key, value in section.items()}
    try:
        return RegimeConfig.model_validate(data)
    except ValidationError as exc:
        raise RegimeConfigError(f"Invalid regime config {file_path}: {_summarize(exc)}") from None
