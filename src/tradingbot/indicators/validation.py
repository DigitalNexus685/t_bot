"""Strict candle-sequence validation. Input is rejected, never repaired."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from tradingbot.domain import Candle, parse_utc_datetime
from tradingbot.indicators.exceptions import InvalidIndicatorInputError


def _describe(candle: Candle, index: int) -> str:
    return f"candle[{index}] ({candle.open_time.isoformat()})"


def _require_homogeneous_closed_known(
    candles: Sequence[Candle], as_of_utc: datetime | None
) -> None:
    first = candles[0]
    for index, candle in enumerate(candles):
        label = _describe(candle, index)
        if candle.symbol != first.symbol or candle.timeframe != first.timeframe:
            raise InvalidIndicatorInputError(
                f"{label} is {candle.symbol} {candle.timeframe.value}, expected "
                f"{first.symbol} {first.timeframe.value}; mixed series are not allowed."
            )
        if not candle.is_closed:
            raise InvalidIndicatorInputError(
                f"{label} is incomplete (is_closed=False); incomplete candles are never "
                "treated as closed."
            )
        if as_of_utc is not None and candle.close_time > as_of_utc:
            raise InvalidIndicatorInputError(
                f"{label} closes at {candle.close_time.isoformat()}, after as_of "
                f"{as_of_utc.isoformat()} (look-ahead data)."
            )


def _require_strictly_ascending(candles: Sequence[Candle]) -> None:
    for index in range(1, len(candles)):
        delta = candles[index].open_time - candles[index - 1].open_time
        label = _describe(candles[index], index)
        if delta == timedelta(0):
            raise InvalidIndicatorInputError(f"{label} duplicates the previous timestamp.")
        if delta < timedelta(0):
            raise InvalidIndicatorInputError(
                f"{label} precedes the previous candle; candles must be strictly ascending."
            )


def _require_contiguous(candles: Sequence[Candle]) -> None:
    duration = candles[0].timeframe.duration
    for index in range(1, len(candles)):
        delta = candles[index].open_time - candles[index - 1].open_time
        if delta == duration:
            continue
        label = _describe(candles[index], index)
        if delta % duration != timedelta(0):
            raise InvalidIndicatorInputError(
                f"{label} is not aligned to the {candles[index].timeframe.value} grid "
                "(overlap or misalignment)."
            )
        raise InvalidIndicatorInputError(
            f"{delta // duration - 1} missing interval(s) before {label}; gaps are never filled."
        )


def validate_candle_sequence(candles: Sequence[Candle], *, as_of: datetime | None = None) -> None:
    """Raise `InvalidIndicatorInputError` unless `candles` is a safe, contiguous closed series.

    Requirements (nothing is ever dropped, sorted, filled, or interpolated):
    - non-empty, with one symbol and one timeframe;
    - every candle is closed (`is_closed=True`);
    - when `as_of` is given, no candle closes after it (look-ahead);
    - strictly ascending `open_time` with no duplicates;
    - each candle opens exactly when the previous one closes (a gap is a missing interval).
    """
    if not candles:
        raise InvalidIndicatorInputError("At least one candle is required.")
    as_of_utc: datetime | None = None
    if as_of is not None:
        try:
            as_of_utc = parse_utc_datetime(as_of)
        except ValueError as exc:
            raise InvalidIndicatorInputError(f"as_of must be timezone-aware: {exc}") from exc
    _require_homogeneous_closed_known(candles, as_of_utc)
    _require_strictly_ascending(candles)
    _require_contiguous(candles)
