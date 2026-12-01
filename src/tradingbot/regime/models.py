"""Immutable regime-classification result and its stable reason / evidence vocabularies."""

from enum import StrEnum, unique
from typing import Final, Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.domain import (
    DataQualityStatus,
    FrozenDecimalMap,
    NonNegativeDecimal,
    Regime,
    Symbol,
    Timeframe,
    UtcDatetime,
    empty_decimal_map,
)
from tradingbot.regime.config import REGIME_MODEL_VERSION, RegimeConfig


@unique
class RegimeReason(StrEnum):
    """Stable reason codes. Each has exactly one defined meaning.

    - `DATA_QUALITY_REJECTED`: the snapshot is not decision-ready (stale, degraded, gapped,
      incomplete tail, invalid) or the candles failed indicator-input validation.
    - `INSUFFICIENT_HISTORY`: fewer candles than `min_history_candles`.
    - `INDICATOR_UNAVAILABLE`: a required indicator value or window is not available.
    - `VOLATILITY_ABOVE_THRESHOLD`: `atr_fraction >= high_volatility_atr_fraction`.
    - `VOLATILITY_EXPANDING`: `atr_fraction >= expansion_ratio * baseline` (and positive).
    - `VOLATILITY_WITHIN_LIMITS`: neither volatility condition holds.
    - `TREND_ALIGNMENT_CONFIRMED`: EMA order, slow-EMA slope, DI ordering and the close's side
      of the mid EMA all agree on one direction (see `trend_evidence`).
    - `TREND_STRENGTH_SUFFICIENT`: `adx >= trend_adx_threshold`.
    - `TREND_STRENGTH_WEAK`: `adx <= range_adx_max`.
    - `TREND_STRENGTH_INDETERMINATE`: `range_adx_max < adx < trend_adx_threshold`.
    - `CONFLICTING_EVIDENCE`: sufficient trend strength but the directional conditions do not
      all agree.
    - `RANGE_CONDITIONS_MET`: weak ADX, flat slow-EMA slope and a narrow fast/slow EMA spread.
    - `NO_REGIME_RULE_MATCHED`: data was usable but no regime rule matched (fail-safe UNKNOWN).
    """

    DATA_QUALITY_REJECTED = "DATA_QUALITY_REJECTED"
    INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
    INDICATOR_UNAVAILABLE = "INDICATOR_UNAVAILABLE"
    VOLATILITY_ABOVE_THRESHOLD = "VOLATILITY_ABOVE_THRESHOLD"
    VOLATILITY_EXPANDING = "VOLATILITY_EXPANDING"
    VOLATILITY_WITHIN_LIMITS = "VOLATILITY_WITHIN_LIMITS"
    TREND_ALIGNMENT_CONFIRMED = "TREND_ALIGNMENT_CONFIRMED"
    TREND_STRENGTH_SUFFICIENT = "TREND_STRENGTH_SUFFICIENT"
    TREND_STRENGTH_WEAK = "TREND_STRENGTH_WEAK"
    TREND_STRENGTH_INDETERMINATE = "TREND_STRENGTH_INDETERMINATE"
    CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE"
    RANGE_CONDITIONS_MET = "RANGE_CONDITIONS_MET"
    NO_REGIME_RULE_MATCHED = "NO_REGIME_RULE_MATCHED"


BLOCKING_REASONS: Final[frozenset[RegimeReason]] = frozenset(
    {
        RegimeReason.DATA_QUALITY_REJECTED,
        RegimeReason.INSUFFICIENT_HISTORY,
        RegimeReason.INDICATOR_UNAVAILABLE,
        RegimeReason.TREND_STRENGTH_INDETERMINATE,
        RegimeReason.CONFLICTING_EVIDENCE,
        RegimeReason.NO_REGIME_RULE_MATCHED,
    }
)
"""Reasons that can only accompany UNKNOWN."""

DATA_UNAVAILABLE_REASONS: Final[frozenset[RegimeReason]] = frozenset(
    {
        RegimeReason.DATA_QUALITY_REJECTED,
        RegimeReason.INSUFFICIENT_HISTORY,
        RegimeReason.INDICATOR_UNAVAILABLE,
    }
)
"""UNKNOWN reasons meaning no evidence was evaluated."""


@unique
class TrendEvidence(StrEnum):
    """Directional evidence, independent of which regime wins precedence."""

    UP = "UP"
    DOWN = "DOWN"
    NONE = "NONE"
    CONFLICTING = "CONFLICTING"
    UNAVAILABLE = "UNAVAILABLE"


@unique
class VolatilityEvidence(StrEnum):
    """Volatility evidence, independent of which regime wins precedence."""

    NORMAL = "NORMAL"
    EXPANDING = "EXPANDING"
    HIGH = "HIGH"
    UNAVAILABLE = "UNAVAILABLE"


class DataQualityContext(BaseModel):
    """Snapshot data-quality facts used by (or blocking) the classification."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decision_ready: bool
    status: DataQualityStatus
    is_stale: bool
    age_seconds: NonNegativeDecimal
    latest_bar_time: UtcDatetime
    candle_count: int = Field(ge=0)
    detail: str | None = Field(default=None, max_length=500)


class RegimeClassification(BaseModel):
    """Deterministic, explainable market-regime classification for one snapshot.

    This is descriptive context only: it is not a signal, a trade decision or a forecast.
    `UNKNOWN` is the fail-safe result and the only possible result for data that is not
    decision-ready. No confidence score is provided because the rules are binary threshold
    tests; use `reasons`, `indicators` and `thresholds` to see how close a result was.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    timeframe: Timeframe
    as_of: UtcDatetime
    regime: Regime
    reasons: tuple[RegimeReason, ...] = Field(min_length=1)
    trend_evidence: TrendEvidence
    volatility_evidence: VolatilityEvidence
    indicators: FrozenDecimalMap = Field(default_factory=empty_decimal_map)
    unavailable_features: tuple[str, ...] = ()
    thresholds: RegimeConfig
    config_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    model_version: str = REGIME_MODEL_VERSION
    data_quality: DataQualityContext
    first_candle_open_time: UtcDatetime | None = None
    latest_candle_open_time: UtcDatetime | None = None
    latest_candle_close_time: UtcDatetime | None = None

    @model_validator(mode="after")
    def _validate_classification(self) -> Self:
        if self.config_fingerprint != self.thresholds.fingerprint():
            raise ValueError("config_fingerprint does not match thresholds.")
        if len(set(self.reasons)) != len(self.reasons):
            raise ValueError("reasons must not contain duplicates.")
        if (
            self.latest_candle_close_time is not None
            and self.latest_candle_close_time > self.as_of
            and RegimeReason.DATA_QUALITY_REJECTED not in self.reasons
        ):
            # A rejected result may still describe the offending look-ahead candle.
            raise ValueError("latest_candle_close_time cannot be after as_of (look-ahead).")
        blocking = BLOCKING_REASONS.intersection(self.reasons)
        if self.regime is Regime.UNKNOWN:
            if not blocking:
                raise ValueError("UNKNOWN requires at least one blocking reason.")
        else:
            if blocking:
                raise ValueError(
                    f"{self.regime.value} cannot carry blocking reasons: "
                    f"{sorted(reason.value for reason in blocking)}."
                )
            if not self.data_quality.decision_ready:
                raise ValueError("A classified regime requires decision-ready data.")
        self._validate_evidence_consistency()
        return self

    def _validate_evidence_consistency(self) -> None:
        unavailable = DATA_UNAVAILABLE_REASONS.intersection(self.reasons)
        evidence_unavailable = (
            self.trend_evidence is TrendEvidence.UNAVAILABLE
            and self.volatility_evidence is VolatilityEvidence.UNAVAILABLE
        )
        if unavailable and not evidence_unavailable:
            raise ValueError("Data-unavailable results must report UNAVAILABLE evidence.")
        if not unavailable and (
            self.trend_evidence is TrendEvidence.UNAVAILABLE
            or self.volatility_evidence is VolatilityEvidence.UNAVAILABLE
        ):
            raise ValueError("Evaluated results must not report UNAVAILABLE evidence.")
        match self.regime:
            case Regime.UPTREND:
                required = self.trend_evidence is TrendEvidence.UP
            case Regime.DOWNTREND:
                required = self.trend_evidence is TrendEvidence.DOWN
            case Regime.HIGH_VOLATILITY:
                required = self.volatility_evidence is VolatilityEvidence.HIGH
            case Regime.EXPANSION:
                required = self.volatility_evidence in (
                    VolatilityEvidence.EXPANDING,
                    VolatilityEvidence.HIGH,
                )
            case Regime.RANGE | Regime.UNKNOWN:
                required = True
            case _ as unreachable:
                assert_never(unreachable)
        if not required:
            raise ValueError(f"Evidence is inconsistent with regime {self.regime.value}.")

    @property
    def is_classified(self) -> bool:
        """True for any regime other than the fail-safe UNKNOWN."""
        return self.regime is not Regime.UNKNOWN
