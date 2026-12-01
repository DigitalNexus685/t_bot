"""Independent exact-rational reference implementations for indicator tests.

These deliberately use `fractions.Fraction` and different algebraic forms from the engine
(no `Decimal` arithmetic, no shared helpers) so they cross-check the engine rather than
repeat it.
"""

from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from math import isqrt

from tradingbot.domain import Candle, DataSourceType, Timeframe
from unit.data_support import BASE_OPEN

SCALE = 18
ULP = Decimal(1).scaleb(-SCALE)
_SQRT_GUARD_DIGITS = 40


def frac(value: Decimal | int | str) -> Fraction:
    return Fraction(Decimal(value))


def round_fraction(value: Fraction, scale: int = SCALE) -> Decimal:
    """Round a Fraction to `scale` decimal places, half-even, using only integer maths."""
    scaled = value * 10**scale
    floor = scaled.numerator // scaled.denominator
    remainder = scaled - floor
    if remainder > Fraction(1, 2) or (remainder == Fraction(1, 2) and floor % 2 == 1):
        floor += 1
    return Decimal(floor).scaleb(-scale)


def fraction_sqrt(value: Fraction) -> Fraction:
    """Square root accurate to ~1e-40 using integer square roots."""
    scale = 10**_SQRT_GUARD_DIGITS
    scaled = value * scale * scale
    return Fraction(isqrt(scaled.numerator // scaled.denominator), scale)


def candles_from_ohlc(
    rows: Sequence[tuple[str, str, str, str]],
    *,
    symbol: str = "BTC/USDT",
    timeframe: Timeframe = Timeframe.M5,
    start_index: int = 0,
    is_closed: bool = True,
) -> list[Candle]:
    """Build contiguous candles from (open, high, low, close) strings on a 5m (or other) grid."""
    step = timeframe.duration
    candles: list[Candle] = []
    for offset, (open_, high, low, close) in enumerate(rows):
        opened = BASE_OPEN + (start_index + offset) * step
        candles.append(
            Candle(
                symbol=symbol,
                timeframe=timeframe,
                open_time=opened,
                close_time=opened + step,
                open=Decimal(open_),
                high=Decimal(high),
                low=Decimal(low),
                close=Decimal(close),
                volume=Decimal(1),
                is_closed=is_closed,
                source_type=DataSourceType.SYNTHETIC,
            )
        )
    return candles


def candles_from_closes(
    closes: Sequence[str],
    *,
    symbol: str = "BTC/USDT",
    timeframe: Timeframe = Timeframe.M5,
    start_index: int = 0,
) -> list[Candle]:
    """Build candles whose open is the previous close and whose range spans open..close."""
    rows: list[tuple[str, str, str, str]] = []
    previous = closes[0]
    for close in closes:
        opened = previous
        high = max(Decimal(opened), Decimal(close))
        low = min(Decimal(opened), Decimal(close))
        rows.append((opened, str(high), str(low), close))
        previous = close
    return candles_from_ohlc(rows, symbol=symbol, timeframe=timeframe, start_index=start_index)


def lcg_ohlc(count: int, *, seed: int = 12345) -> list[tuple[str, str, str, str]]:
    """Deterministic pseudo-random OHLC walk (linear congruential generator, no `random`)."""
    state = seed

    def draw(modulus: int) -> int:
        nonlocal state
        state = (state * 1103515245 + 12345) % 2**31
        return (state >> 8) % modulus

    price = Decimal("100.000")
    rows: list[tuple[str, str, str, str]] = []
    for _ in range(count):
        step = Decimal(draw(3001) - 1500) / 1000
        close = price + step
        high = max(price, close) + Decimal(draw(800)) / 1000
        low = min(price, close) - Decimal(draw(800)) / 1000
        rows.append((str(price), str(high), str(low), str(close)))
        price = close
    return rows


def assert_matches(
    actual: Sequence[Decimal | None], expected: Sequence[Fraction | None], *, ulps: int = 1
) -> None:
    """Compare engine output with exact references (within `ulps` of the 18-place scale)."""
    assert len(actual) == len(expected)
    for index, (got, want) in enumerate(zip(actual, expected, strict=True)):
        if want is None:
            assert got is None, f"index {index}: expected warm-up, got {got}"
        else:
            assert got is not None, f"index {index}: unexpected warm-up"
            assert abs(got - round_fraction(want)) <= ULP * ulps, f"index {index}: {got} != {want}"


def shifted(candle: Candle, minutes: int) -> Candle:
    delta = timedelta(minutes=minutes)
    return candle.model_copy(
        update={"open_time": candle.open_time + delta, "close_time": candle.close_time + delta}
    )


def ref_sma(closes: Sequence[Fraction], period: int) -> list[Fraction | None]:
    return [
        None if i < period - 1 else sum(closes[i - period + 1 : i + 1], Fraction(0)) / period
        for i in range(len(closes))
    ]


def ref_ema(closes: Sequence[Fraction], period: int) -> list[Fraction | None]:
    out: list[Fraction | None] = [None] * len(closes)
    if len(closes) < period:
        return out
    alpha = Fraction(2, period + 1)
    previous = sum(closes[:period], Fraction(0)) / period
    out[period - 1] = previous
    for i in range(period, len(closes)):
        previous = alpha * closes[i] + (1 - alpha) * previous
        out[i] = previous
    return out


def ref_rsi(closes: Sequence[Fraction], period: int) -> list[Fraction | None]:
    """Wilder RSI via the textbook RS form, 100 - 100 / (1 + RS)."""
    out: list[Fraction | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    avg_gain = sum((max(d, Fraction(0)) for d in deltas[:period]), Fraction(0)) / period
    avg_loss = sum((max(-d, Fraction(0)) for d in deltas[:period]), Fraction(0)) / period

    def value(gain: Fraction, loss: Fraction) -> Fraction:
        if gain == 0 and loss == 0:
            return Fraction(50)
        if loss == 0:
            return Fraction(100)
        return 100 - 100 / (1 + gain / loss)

    out[period] = value(avg_gain, avg_loss)
    for i in range(period, len(deltas)):
        avg_gain += (max(deltas[i], Fraction(0)) - avg_gain) / period
        avg_loss += (max(-deltas[i], Fraction(0)) - avg_loss) / period
        out[i + 1] = value(avg_gain, avg_loss)
    return out


def _true_range(high: Fraction, low: Fraction, previous_close: Fraction) -> Fraction:
    return max(high - low, abs(high - previous_close), abs(low - previous_close))


def ref_atr(
    highs: Sequence[Fraction],
    lows: Sequence[Fraction],
    closes: Sequence[Fraction],
    period: int,
) -> list[Fraction | None]:
    """Wilder ATR in the incremental form ATR_{t-1} + (TR_t - ATR_{t-1}) / n."""
    out: list[Fraction | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    ranges = [Fraction(0)] + [
        _true_range(highs[i], lows[i], closes[i - 1]) for i in range(1, len(closes))
    ]
    state = sum(ranges[1 : period + 1], Fraction(0)) / period
    out[period] = state
    for i in range(period + 1, len(closes)):
        state += (ranges[i] - state) / period
        out[i] = state
    return out


def ref_adx(
    highs: Sequence[Fraction],
    lows: Sequence[Fraction],
    closes: Sequence[Fraction],
    period: int,
) -> list[tuple[Fraction, Fraction, Fraction] | None]:
    """Wilder ADX using *average*-form smoothing (the engine uses the sum form)."""
    count = len(closes)
    out: list[tuple[Fraction, Fraction, Fraction] | None] = [None] * count
    if count < 2 * period:
        return out
    zero = Fraction(0)
    tr = [zero] * count
    plus = [zero] * count
    minus = [zero] * count
    for i in range(1, count):
        tr[i] = _true_range(highs[i], lows[i], closes[i - 1])
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus[i] = up if (up > down and up > 0) else zero
        minus[i] = down if (down > up and down > 0) else zero

    avg_tr = sum(tr[1 : period + 1], zero) / period
    avg_plus = sum(plus[1 : period + 1], zero) / period
    avg_minus = sum(minus[1 : period + 1], zero) / period
    dx: list[Fraction] = []
    adx_value = zero
    for i in range(period, count):
        if i > period:
            avg_tr += (tr[i] - avg_tr) / period
            avg_plus += (plus[i] - avg_plus) / period
            avg_minus += (minus[i] - avg_minus) / period
        plus_di = zero if avg_tr == 0 else 100 * avg_plus / avg_tr
        minus_di = zero if avg_tr == 0 else 100 * avg_minus / avg_tr
        di_sum = plus_di + minus_di
        dx.append(zero if di_sum == 0 else 100 * abs(plus_di - minus_di) / di_sum)
        if i == 2 * period - 1:
            adx_value = sum(dx, zero) / period
        elif i > 2 * period - 1:
            adx_value += (dx[-1] - adx_value) / period
        if i >= 2 * period - 1:
            out[i] = (adx_value, plus_di, minus_di)
    return out


def ref_bollinger(
    closes: Sequence[Fraction], period: int, multiplier: Fraction
) -> list[tuple[Fraction, Fraction, Fraction] | None]:
    """Population-sigma bands using E[x^2] - E[x]^2 (the engine uses the two-pass form)."""
    out: list[tuple[Fraction, Fraction, Fraction] | None] = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1 : i + 1]
        mean = sum(window, Fraction(0)) / period
        variance = sum((x * x for x in window), Fraction(0)) / period - mean * mean
        sigma = fraction_sqrt(variance)
        out[i] = (mean, mean + multiplier * sigma, mean - multiplier * sigma)
    return out
