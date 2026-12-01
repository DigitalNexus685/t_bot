"""Deterministic synthetic market scenarios and snapshot builders for regime tests.

Scenarios are generated from explicit, documented constructions (compounded drift, a
triangle wave, calm-then-volatile blocks), so the expected regime follows from how the data
was built and not from the classifier under test.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal

from tradingbot.domain import (
    Candle,
    DataFreshness,
    DataQualityStatus,
    MarketSnapshot,
    Timeframe,
)
from unit.data_support import BASE_OPEN, STEP
from unit.indicator_reference import candles_from_ohlc

Row = tuple[str, str, str, str]
_QUANT = Decimal("0.00000001")
_START = Decimal(100)


def _fmt(value: Decimal) -> str:
    return str(value.quantize(_QUANT))


def _row(open_: Decimal, close: Decimal, half_range: Decimal) -> Row:
    """OHLC row whose high/low extend `half_range` (a fraction of price) beyond open/close."""
    high = max(open_, close) * (1 + half_range)
    low = min(open_, close) * (1 - half_range)
    return (_fmt(open_), _fmt(high), _fmt(low), _fmt(close))


def drift_rows(
    count: int,
    step: str,
    *,
    start: Decimal = _START,
    half_range: str = "0.001",
) -> list[Row]:
    """Close compounds by `(1 + step)` each candle (positive = rising, negative = falling)."""
    rows: list[Row] = []
    price = start
    factor = 1 + Decimal(step)
    for _ in range(count):
        nxt = (price * factor).quantize(_QUANT)
        rows.append(_row(price, nxt, Decimal(half_range)))
        price = nxt
    return rows


def triangle_rows(
    count: int,
    *,
    start: Decimal = _START,
    step: str = "0.1",
    half_range: str = "0.0005",
) -> list[Row]:
    """Close follows a period-8 triangle wave (0, +1, +2, +1, 0, -1, -2, -1) x `step`."""
    offsets = (0, 1, 2, 1, 0, -1, -2, -1)
    rows: list[Row] = []
    previous = start
    for index in range(count):
        close = start + offsets[(index + 1) % 8] * Decimal(step)
        rows.append(_row(previous, close, Decimal(half_range)))
        previous = close
    return rows


def swing_rows(
    count: int,
    *,
    start: Decimal,
    move: str,
    half_range: str,
) -> list[Row]:
    """Alternating up/down closes of +/- `move` (a price fraction) with wide candles."""
    rows: list[Row] = []
    price = start
    for index in range(count):
        factor = 1 + Decimal(move) if index % 2 == 0 else 1 - Decimal(move)
        nxt = (price * factor).quantize(_QUANT)
        rows.append(_row(price, nxt, Decimal(half_range)))
        price = nxt
    return rows


def last_close(rows: Sequence[Row]) -> Decimal:
    return Decimal(rows[-1][3])


def flat_rows(count: int, price: str = "100") -> list[Row]:
    return [(price, price, price, price)] * count


def uptrend_rows(count: int = 500) -> list[Row]:
    return drift_rows(count, "0.003")


def downtrend_rows(count: int = 500) -> list[Row]:
    return drift_rows(count, "-0.003")


def range_rows(count: int = 500) -> list[Row]:
    return triangle_rows(count)


def expansion_rows() -> list[Row]:
    """450 calm triangle candles, then 10 candles with ~1.2% ranges (ATR% about 0.7%)."""
    calm = triangle_rows(450)
    return [*calm, *swing_rows(10, start=last_close(calm), move="0.002", half_range="0.005")]


def high_volatility_rows() -> list[Row]:
    """450 calm candles, then 50 candles with ~6% ranges (ATR% about 6%)."""
    calm = triangle_rows(450)
    return [*calm, *swing_rows(50, start=last_close(calm), move="0.02", half_range="0.01")]


def high_and_expanding_rows() -> list[Row]:
    """450 calm candles, then 20 candles with ~3% ranges: ATR% is high AND far above baseline."""
    calm = triangle_rows(450)
    return [*calm, *swing_rows(20, start=last_close(calm), move="0.03", half_range="0.015")]


def reversal_rows() -> list[Row]:
    """470 candles of steady uptrend, then 30 falling candles: strong ADX, conflicting direction."""
    up = uptrend_rows(470)
    return [*up, *drift_rows(30, "-0.003", start=last_close(up))]


def snapshot_for(
    candles: Sequence[Candle],
    *,
    quality: DataQualityStatus = DataQualityStatus.OK,
    timestamp: datetime | None = None,
    max_staleness: timedelta = STEP,
    validate: bool = True,
) -> MarketSnapshot:
    """Build a `MarketSnapshot` directly (as_of defaults to the latest candle's close).

    `validate=False` bypasses the domain model validators (`model_construct`) to simulate a
    corrupted snapshot, so the detector's own defenses can be tested.
    """
    as_of = timestamp if timestamp is not None else candles[-1].close_time
    latest_close = candles[-1].close_time
    age = as_of - latest_close
    freshness = DataFreshness(
        as_of=as_of,
        latest_bar_time=latest_close,
        age_seconds=Decimal(int(age.total_seconds())),
        max_allowed_staleness_seconds=Decimal(int(max_staleness.total_seconds())),
        is_stale=age > max_staleness,
    )
    factory = MarketSnapshot if validate else MarketSnapshot.model_construct
    return factory(
        symbol=candles[0].symbol,
        timeframe=candles[0].timeframe,
        timestamp=as_of,
        candles=tuple(candles),
        quality=quality,
        freshness=freshness,
    )


def candles_for(rows: Sequence[Row], *, timeframe: Timeframe = Timeframe.M5) -> list[Candle]:
    return candles_from_ohlc(rows, timeframe=timeframe)


def snapshot_from_rows(rows: Sequence[Row]) -> MarketSnapshot:
    return snapshot_for(candles_for(rows))


__all__ = [
    "BASE_OPEN",
    "STEP",
    "Row",
    "candles_for",
    "downtrend_rows",
    "drift_rows",
    "expansion_rows",
    "flat_rows",
    "high_and_expanding_rows",
    "high_volatility_rows",
    "last_close",
    "range_rows",
    "reversal_rows",
    "snapshot_for",
    "snapshot_from_rows",
    "swing_rows",
    "triangle_rows",
    "uptrend_rows",
]
