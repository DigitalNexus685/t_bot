"""Immutable indicator parameter specs and result structures."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final, Literal, Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tradingbot.domain import (
    FrozenDecimalMap,
    PositiveDecimal,
    Symbol,
    Timeframe,
    UtcDatetime,
    empty_decimal_map,
)
from tradingbot.indicators.exceptions import IndicatorNotReadyError

MAX_PERIOD: Final[int] = 10_000
"""Pathological-input guard for indicator periods (an unvalidated engineering bound)."""

MAX_BOLLINGER_MULTIPLIER: Final[Decimal] = Decimal(10)
"""Upper bound for the Bollinger standard-deviation multiplier (an unvalidated hypothesis)."""

VALUE_NAME: Final[str] = "value"
ADX_VALUE_NAMES: Final[tuple[str, ...]] = ("adx", "plus_di", "minus_di")
BOLLINGER_VALUE_NAMES: Final[tuple[str, ...]] = ("middle", "upper", "lower")

_Period = Annotated[int, Field(strict=True, ge=1, le=MAX_PERIOD)]
_PeriodAtLeastTwo = Annotated[int, Field(strict=True, ge=2, le=MAX_PERIOD)]


class IndicatorStatus(StrEnum):
    """Whether an indicator value is available.

    `WARMUP` points carry **no values** (never zero placeholders) and must not be used for
    decisions. `READY` points carry every value named by the indicator spec.
    """

    WARMUP = "WARMUP"
    READY = "READY"


class _SpecBase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SmaSpec(_SpecBase):
    """Simple Moving Average of closes. Requires `period` candles."""

    indicator: Literal["SMA"] = "SMA"
    period: _Period

    @property
    def min_candles(self) -> int:
        return self.period

    @property
    def value_names(self) -> tuple[str, ...]:
        return (VALUE_NAME,)


class EmaSpec(_SpecBase):
    """Exponential Moving Average of closes (SMA-seeded). Requires `period` candles."""

    indicator: Literal["EMA"] = "EMA"
    period: _Period

    @property
    def min_candles(self) -> int:
        return self.period

    @property
    def value_names(self) -> tuple[str, ...]:
        return (VALUE_NAME,)


class RsiSpec(_SpecBase):
    """Wilder Relative Strength Index of closes. Requires `period + 1` candles."""

    indicator: Literal["RSI"] = "RSI"
    period: _PeriodAtLeastTwo

    @property
    def min_candles(self) -> int:
        return self.period + 1

    @property
    def value_names(self) -> tuple[str, ...]:
        return (VALUE_NAME,)


class AtrSpec(_SpecBase):
    """Wilder Average True Range. Requires `period + 1` candles."""

    indicator: Literal["ATR"] = "ATR"
    period: _Period

    @property
    def min_candles(self) -> int:
        return self.period + 1

    @property
    def value_names(self) -> tuple[str, ...]:
        return (VALUE_NAME,)


class AdxSpec(_SpecBase):
    """Wilder Average Directional Index with +DI/-DI. Requires `2 * period` candles."""

    indicator: Literal["ADX"] = "ADX"
    period: _PeriodAtLeastTwo

    @property
    def min_candles(self) -> int:
        return 2 * self.period

    @property
    def value_names(self) -> tuple[str, ...]:
        return ADX_VALUE_NAMES


class BollingerSpec(_SpecBase):
    """Bollinger Bands (population standard deviation). Requires `period` candles."""

    indicator: Literal["BOLLINGER"] = "BOLLINGER"
    period: _PeriodAtLeastTwo
    multiplier: PositiveDecimal

    @field_validator("multiplier")
    @classmethod
    def _limit_multiplier(cls, value: Decimal) -> Decimal:
        if value > MAX_BOLLINGER_MULTIPLIER:
            raise ValueError(f"multiplier cannot exceed {MAX_BOLLINGER_MULTIPLIER}.")
        return value

    @property
    def min_candles(self) -> int:
        return self.period

    @property
    def value_names(self) -> tuple[str, ...]:
        return BOLLINGER_VALUE_NAMES


IndicatorSpec = Annotated[
    SmaSpec | EmaSpec | RsiSpec | AtrSpec | AdxSpec | BollingerSpec,
    Field(discriminator="indicator"),
]


def describe_spec(spec: IndicatorSpec) -> str:
    """Return a compact human-readable label such as `EMA(20)` or `BOLLINGER(20, 2)`."""
    match spec:
        case SmaSpec() | EmaSpec() | RsiSpec() | AtrSpec() | AdxSpec():
            return f"{spec.indicator}({spec.period})"
        case BollingerSpec():
            return f"{spec.indicator}({spec.period}, {spec.multiplier})"
        case _ as unreachable:
            assert_never(unreachable)


class IndicatorPoint(BaseModel):
    """Indicator output aligned with one source candle.

    `open_time` identifies the source candle. The value is only knowable once that candle
    has closed, i.e. at `open_time + timeframe.duration`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    open_time: UtcDatetime
    status: IndicatorStatus
    values: FrozenDecimalMap = Field(default_factory=empty_decimal_map)

    @model_validator(mode="after")
    def _validate_status_matches_values(self) -> Self:
        match self.status:
            case IndicatorStatus.WARMUP:
                if self.values:
                    raise ValueError("WARMUP points must not carry values.")
            case IndicatorStatus.READY:
                if not self.values:
                    raise ValueError("READY points must carry values.")
            case _ as unreachable:
                assert_never(unreachable)
        return self

    @property
    def is_ready(self) -> bool:
        return self.status is IndicatorStatus.READY

    def require_ready(self) -> Self:
        """Raise `IndicatorNotReadyError` for a warm-up point."""
        if not self.is_ready:
            raise IndicatorNotReadyError(
                f"Indicator value at {self.open_time.isoformat()} is still in warm-up."
            )
        return self


class IndicatorSeries(BaseModel):
    """Chronological indicator results for one instrument, aligned 1:1 with source candles.

    The first `spec.min_candles - 1` points are `WARMUP` (all of them if fewer candles were
    supplied); every later point is `READY`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    timeframe: Timeframe
    spec: IndicatorSpec
    points: tuple[IndicatorPoint, ...]

    @model_validator(mode="after")
    def _validate_series(self) -> Self:
        if not self.points:
            raise ValueError("IndicatorSeries requires at least one point.")
        duration = self.timeframe.duration
        ready_from = self.spec.min_candles - 1
        expected_names = set(self.spec.value_names)
        for index, point in enumerate(self.points):
            if index > 0 and point.open_time - self.points[index - 1].open_time != duration:
                raise ValueError("Series points must be contiguous at the timeframe interval.")
            if point.is_ready != (index >= ready_from):
                raise ValueError(
                    f"Point {index} has status {point.status.value}, inconsistent with the "
                    f"{self.spec.min_candles}-candle warm-up requirement."
                )
            if point.is_ready and set(point.values) != expected_names:
                raise ValueError(
                    f"READY point values {sorted(point.values)} must equal "
                    f"{sorted(expected_names)}."
                )
        return self

    @property
    def warmup_candles(self) -> int:
        """Number of leading candles that can never produce a value."""
        return self.spec.min_candles - 1

    @property
    def latest(self) -> IndicatorPoint:
        return self.points[-1]

    @property
    def latest_as_of(self) -> datetime:
        """Time at which the latest point became knowable (its source candle's close)."""
        return self.latest.open_time + self.timeframe.duration

    @property
    def ready_points(self) -> tuple[IndicatorPoint, ...]:
        return tuple(point for point in self.points if point.is_ready)

    def require_latest_ready(self) -> IndicatorPoint:
        """Return the latest point, raising `IndicatorNotReadyError` during warm-up."""
        return self.latest.require_ready()
