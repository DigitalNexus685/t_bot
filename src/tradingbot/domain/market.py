"""Normalized market data contracts: Candle, DataFreshness, and MarketSnapshot."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.domain.enums import DataQualityStatus, DataSourceType, Regime, Timeframe
from tradingbot.domain.exceptions import (
    CandleIntegrityError,
    IncompleteCandleError,
    StaleMarketDataError,
)
from tradingbot.domain.primitives import (
    FrozenDecimalMap,
    NonNegativeDecimal,
    PositiveDecimal,
    SourceIdentifier,
    Symbol,
    UtcDatetime,
    empty_decimal_map,
)


class Candle(BaseModel):
    """Normalized OHLCV market bar over canonical half-open UTC interval `[open_time, close_time)`.

    Timestamp convention:
    - `open_time` is the inclusive UTC start of the bar.
    - `close_time` is the exclusive UTC end boundary (`open_time + timeframe.duration`).
    - Strategies and indicators must check `is_closed` (or call `require_closed()`) before
      treating a candle as a completed bar.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    timeframe: Timeframe
    open_time: UtcDatetime
    close_time: UtcDatetime
    open: PositiveDecimal
    high: PositiveDecimal
    low: PositiveDecimal
    close: PositiveDecimal
    volume: NonNegativeDecimal
    is_closed: bool
    exchange: SourceIdentifier = "unknown"
    source: SourceIdentifier = "unknown"
    source_type: DataSourceType = DataSourceType.EXCHANGE

    @model_validator(mode="after")
    def _validate_candle_invariants(self) -> Self:
        if self.close_time <= self.open_time:
            raise CandleIntegrityError(
                f"Candle close_time ({self.close_time.isoformat()}) must be strictly after "
                f"open_time ({self.open_time.isoformat()})."
            )
        expected_close = self.open_time + self.timeframe.duration
        if self.close_time != expected_close:
            raise CandleIntegrityError(
                f"Candle [{self.open_time.isoformat()}, {self.close_time.isoformat()}) "
                f"does not match timeframe {self.timeframe.value!r} duration "
                f"(expected close_time {expected_close.isoformat()})."
            )
        if self.high < self.low:
            raise CandleIntegrityError(
                f"Candle high ({self.high}) cannot be below low ({self.low})."
            )
        if self.high < self.open or self.high < self.close:
            raise CandleIntegrityError(
                f"Candle high ({self.high}) must be >= open ({self.open}) and close ({self.close})."
            )
        if self.low > self.open or self.low > self.close:
            raise CandleIntegrityError(
                f"Candle low ({self.low}) must be <= open ({self.open}) and close ({self.close})."
            )
        return self

    def require_closed(self) -> Self:
        """Raise `IncompleteCandleError` if this candle has not yet closed."""
        if not self.is_closed:
            raise IncompleteCandleError(
                f"Candle {self.symbol} {self.timeframe.value} opening at "
                f"{self.open_time.isoformat()} is incomplete (is_closed=False)."
            )
        return self


class DataFreshness(BaseModel):
    """Metadata describing market data staleness at snapshot evaluation time."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    as_of: UtcDatetime
    latest_bar_time: UtcDatetime
    age_seconds: NonNegativeDecimal
    max_allowed_staleness_seconds: PositiveDecimal
    is_stale: bool

    @model_validator(mode="after")
    def _validate_freshness_consistency(self) -> Self:
        if self.as_of < self.latest_bar_time:
            raise ValueError(
                f"Freshness as_of ({self.as_of.isoformat()}) cannot precede "
                f"latest_bar_time ({self.latest_bar_time.isoformat()})."
            )
        exceeds_limit = self.age_seconds > self.max_allowed_staleness_seconds
        if exceeds_limit and not self.is_stale:
            raise ValueError(
                f"age_seconds ({self.age_seconds}) exceeds max_allowed_staleness_seconds "
                f"({self.max_allowed_staleness_seconds}), so is_stale must be True."
            )
        return self


class MarketSnapshot(BaseModel):
    """Immutable, exchange-independent market state passed to regime and strategy evaluators."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    timeframe: Timeframe
    timestamp: UtcDatetime
    candles: tuple[Candle, ...]
    quality: DataQualityStatus
    freshness: DataFreshness
    regime: Regime = Regime.UNKNOWN
    features: FrozenDecimalMap = Field(default_factory=empty_decimal_map)

    @model_validator(mode="after")
    def _validate_snapshot_invariants(self) -> Self:
        if self.freshness.as_of != self.timestamp:
            raise ValueError("MarketSnapshot freshness.as_of must equal snapshot.timestamp.")
        for index, candle in enumerate(self.candles):
            if candle.symbol != self.symbol:
                raise ValueError(
                    f"Candle[{index}] symbol {candle.symbol!r} mismatches snapshot "
                    f"symbol {self.symbol!r}."
                )
            if candle.timeframe != self.timeframe:
                raise ValueError(
                    f"Candle[{index}] timeframe {candle.timeframe.value!r} mismatches snapshot "
                    f"timeframe {self.timeframe.value!r}."
                )
            if index > 0:
                prev = self.candles[index - 1]
                if candle.open_time <= prev.open_time:
                    raise ValueError(
                        "MarketSnapshot candles must be strictly ascending by open_time "
                        "without duplicates."
                    )
                if not prev.is_closed:
                    raise ValueError(
                        "Only the final tail candle in a MarketSnapshot may be incomplete "
                        "(all historical bars must have is_closed=True)."
                    )
            if candle.is_closed and candle.close_time > self.timestamp:
                raise ValueError(
                    f"Look-ahead violation: closed candle close_time "
                    f"({candle.close_time.isoformat()}) exceeds snapshot timestamp "
                    f"({self.timestamp.isoformat()})."
                )
            if not candle.is_closed and candle.open_time > self.timestamp:
                raise ValueError(
                    f"Look-ahead violation: incomplete candle open_time "
                    f"({candle.open_time.isoformat()}) exceeds snapshot timestamp "
                    f"({self.timestamp.isoformat()})."
                )
        return self

    @property
    def completed_candles(self) -> tuple[Candle, ...]:
        """Return only closed candles safe for completed-bar indicator/strategy evaluation."""
        return tuple(candle for candle in self.candles if candle.is_closed)

    @property
    def has_incomplete_tail_candle(self) -> bool:
        """Return True if the latest bar in `candles` is still forming (`is_closed=False`)."""
        return bool(self.candles) and not self.candles[-1].is_closed

    def require_decision_ready(self) -> Self:
        """Assert that snapshot is complete, closed-bar aligned, fresh, and `DataQualityStatus.OK`.

        Strategies must call this (or rely on the orchestrator gate) so incomplete, stale,
        or degraded market data cannot accidentally produce tradeable signals.
        """
        if not self.candles:
            raise StaleMarketDataError(
                f"MarketSnapshot for {self.symbol} {self.timeframe.value} contains no candles."
            )
        self.candles[-1].require_closed()
        if self.freshness.is_stale:
            raise StaleMarketDataError(
                f"MarketSnapshot for {self.symbol} is stale (age={self.freshness.age_seconds}s)."
            )
        if self.quality is not DataQualityStatus.OK:
            raise StaleMarketDataError(
                f"MarketSnapshot quality for {self.symbol} is {self.quality.value}, expected OK."
            )
        return self
