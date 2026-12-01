"""Public historical indicator API: validated candles in, immutable series out."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import assert_never

from tradingbot.domain import Candle, MarketSnapshot
from tradingbot.indicators import calculations
from tradingbot.indicators.exceptions import InvalidIndicatorInputError
from tradingbot.indicators.models import (
    ADX_VALUE_NAMES,
    BOLLINGER_VALUE_NAMES,
    VALUE_NAME,
    AdxSpec,
    AtrSpec,
    BollingerSpec,
    EmaSpec,
    IndicatorPoint,
    IndicatorSeries,
    IndicatorSpec,
    IndicatorStatus,
    RsiSpec,
    SmaSpec,
)
from tradingbot.indicators.validation import validate_candle_sequence


def _scalar_rows(values: Sequence[Decimal | None]) -> list[Mapping[str, Decimal] | None]:
    return [None if value is None else {VALUE_NAME: value} for value in values]


def _compute_rows(
    candles: Sequence[Candle], spec: IndicatorSpec
) -> list[Mapping[str, Decimal] | None]:
    closes = [candle.close for candle in candles]
    match spec:
        case SmaSpec():
            return _scalar_rows(calculations.sma(closes, spec.period))
        case EmaSpec():
            return _scalar_rows(calculations.ema(closes, spec.period))
        case RsiSpec():
            return _scalar_rows(calculations.rsi(closes, spec.period))
        case AtrSpec():
            highs = [candle.high for candle in candles]
            lows = [candle.low for candle in candles]
            return _scalar_rows(calculations.atr(highs, lows, closes, spec.period))
        case AdxSpec():
            highs = [candle.high for candle in candles]
            lows = [candle.low for candle in candles]
            adx_rows = calculations.adx(highs, lows, closes, spec.period)
            return [
                None
                if row is None
                else dict(zip(ADX_VALUE_NAMES, (row.adx, row.plus_di, row.minus_di), strict=True))
                for row in adx_rows
            ]
        case BollingerSpec():
            band_rows = calculations.bollinger(closes, spec.period, spec.multiplier)
            return [
                None
                if row is None
                else dict(
                    zip(BOLLINGER_VALUE_NAMES, (row.middle, row.upper, row.lower), strict=True)
                )
                for row in band_rows
            ]
        case _ as unreachable:
            assert_never(unreachable)


def _build_series(candles: Sequence[Candle], spec: IndicatorSpec) -> IndicatorSeries:
    rows = _compute_rows(candles, spec)
    points = tuple(
        IndicatorPoint(open_time=candle.open_time, status=IndicatorStatus.WARMUP)
        if row is None
        else IndicatorPoint(open_time=candle.open_time, status=IndicatorStatus.READY, values=row)
        for candle, row in zip(candles, rows, strict=True)
    )
    return IndicatorSeries(
        symbol=candles[0].symbol,
        timeframe=candles[0].timeframe,
        spec=spec,
        points=points,
    )


def calculate_indicators(
    candles: Sequence[Candle],
    specs: Sequence[IndicatorSpec],
    *,
    as_of: datetime | None = None,
) -> tuple[IndicatorSeries, ...]:
    """Calculate several indicators over one validated, closed, contiguous candle sequence.

    The sequence is validated once (see `validate_candle_sequence`); invalid input raises
    `InvalidIndicatorInputError` and produces no values. Fewer candles than an indicator's
    `min_candles` yields a series made entirely of `WARMUP` points, never an error.
    Results are returned in the order of `specs`; the inputs are never modified.
    """
    if not specs:
        raise InvalidIndicatorInputError("At least one indicator spec is required.")
    validate_candle_sequence(candles, as_of=as_of)
    return tuple(_build_series(candles, spec) for spec in specs)


def calculate_indicator(
    candles: Sequence[Candle],
    spec: IndicatorSpec,
    *,
    as_of: datetime | None = None,
) -> IndicatorSeries:
    """Calculate a single indicator (see `calculate_indicators`)."""
    return calculate_indicators(candles, [spec], as_of=as_of)[0]


def calculate_indicators_for_snapshot(
    snapshot: MarketSnapshot, specs: Sequence[IndicatorSpec]
) -> tuple[IndicatorSeries, ...]:
    """Calculate indicators from a decision-ready `MarketSnapshot`.

    `snapshot.require_decision_ready()` is enforced first, so incomplete, stale, gapped,
    degraded, or invalid market data raises the existing domain error and yields no values.
    The snapshot timestamp is used as `as_of`.
    """
    snapshot.require_decision_ready()
    return calculate_indicators(snapshot.candles, specs, as_of=snapshot.timestamp)
