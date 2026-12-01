"""Pure, deterministic indicator mathematics over `Decimal` sequences.

Conventions (see `docs/architecture.md`, Section 9):

- Every function returns one entry per input element; `None` marks an unavailable (warm-up)
  value. Zero is never used as a placeholder.
- All arithmetic runs in a dedicated local context (100 significant digits, round-half-even,
  overflow/underflow/invalid results raise), independent of the ambient `decimal` context.
  Only division and square roots can round, at ~1e-100 relative error.
- Recursive state (EMA, Wilder averages) is kept at working precision. Each *output* value is
  quantized once to `OUTPUT_SCALE` decimal places with round-half-even.
- No binary floating point is used.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    Underflow,
    localcontext,
)
from typing import Final

OUTPUT_SCALE: Final[int] = 18
_QUANTUM: Final[Decimal] = Decimal(1).scaleb(-OUTPUT_SCALE)
_ZERO: Final[Decimal] = Decimal(0)
_HUNDRED: Final[Decimal] = Decimal(100)
_FIFTY: Final[Decimal] = Decimal(50)


@dataclass(frozen=True, slots=True)
class AdxValue:
    """ADX with its directional indicators (all quantized to `OUTPUT_SCALE`)."""

    adx: Decimal
    plus_di: Decimal
    minus_di: Decimal


@dataclass(frozen=True, slots=True)
class BollingerValue:
    """Bollinger bands (all quantized to `OUTPUT_SCALE`)."""

    middle: Decimal
    upper: Decimal
    lower: Decimal


def _working_context() -> Context:
    return Context(
        prec=100,
        rounding=ROUND_HALF_EVEN,
        Emin=-999,
        Emax=999,
        traps=[InvalidOperation, DivisionByZero, Overflow, Underflow],
    )


def _quantize(value: Decimal) -> Decimal:
    """Round to the fixed output scale (round-half-even in the active context)."""
    return value.quantize(_QUANTUM)


def _require_period(period: int, minimum: int) -> None:
    if period < minimum:
        raise ValueError(f"period must be at least {minimum}, got {period}.")


def sma(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """Simple moving average: mean of the last `period` values (exact rolling sum).

    First value at index `period - 1`.
    """
    _require_period(period, 1)
    result: list[Decimal | None] = [None] * len(values)
    with localcontext(_working_context()):
        total = _ZERO
        for index, value in enumerate(values):
            total += value
            if index >= period:
                total -= values[index - period]
            if index >= period - 1:
                result[index] = _quantize(total / period)
    return result


def ema(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """Exponential moving average, alpha = 2 / (period + 1), SMA-seeded.

    The seed (SMA of the first `period` values) is the first output at index `period - 1`;
    afterwards `EMA_t = EMA_{t-1} + alpha * (P_t - EMA_{t-1})`.
    """
    _require_period(period, 1)
    result: list[Decimal | None] = [None] * len(values)
    if len(values) < period:
        return result
    with localcontext(_working_context()):
        alpha = Decimal(2) / Decimal(period + 1)
        state = sum(values[:period], _ZERO) / period
        result[period - 1] = _quantize(state)
        for index in range(period, len(values)):
            state += alpha * (values[index] - state)
            result[index] = _quantize(state)
    return result


def _rsi_from_averages(avg_gain: Decimal, avg_loss: Decimal) -> Decimal:
    total = avg_gain + avg_loss
    if total == _ZERO:
        return _FIFTY  # flat window: documented neutral convention
    return _HUNDRED * avg_gain / total


def rsi(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """Wilder RSI. First value at index `period` (needs `period + 1` values).

    `RSI = 100 * AG / (AG + AL)` (algebraically `100 - 100 / (1 + AG / AL)`), so it is
    bounded to [0, 100] by construction: zero losses -> 100, zero gains -> 0, and a window
    with no movement at all (AG = AL = 0) -> 50 (neutral convention).
    """
    _require_period(period, 2)
    result: list[Decimal | None] = [None] * len(values)
    if len(values) <= period:
        return result
    with localcontext(_working_context()):
        gains: list[Decimal] = []
        losses: list[Decimal] = []
        for index in range(1, len(values)):
            change = values[index] - values[index - 1]
            gains.append(change if change > _ZERO else _ZERO)
            losses.append(-change if change < _ZERO else _ZERO)
        avg_gain = sum(gains[:period], _ZERO) / period
        avg_loss = sum(losses[:period], _ZERO) / period
        result[period] = _quantize(_rsi_from_averages(avg_gain, avg_loss))
        for offset in range(period, len(gains)):
            avg_gain = (avg_gain * (period - 1) + gains[offset]) / period
            avg_loss = (avg_loss * (period - 1) + losses[offset]) / period
            result[offset + 1] = _quantize(_rsi_from_averages(avg_gain, avg_loss))
    return result


def true_ranges(
    highs: Sequence[Decimal], lows: Sequence[Decimal], closes: Sequence[Decimal]
) -> list[Decimal | None]:
    """True Range: `max(H-L, |H-C_prev|, |L-C_prev|)`; index 0 is `None` (no previous close)."""
    result: list[Decimal | None] = [None] * len(closes)
    with localcontext(_working_context()):
        for index in range(1, len(closes)):
            previous_close = closes[index - 1]
            result[index] = max(
                highs[index] - lows[index],
                abs(highs[index] - previous_close),
                abs(lows[index] - previous_close),
            )
    return result


def _present(values: Sequence[Decimal | None], start: int, stop: int) -> list[Decimal]:
    window: list[Decimal] = []
    for item in values[start:stop]:
        if item is None:
            raise ValueError("internal error: missing value inside a required window.")
        window.append(item)
    return window


def atr(
    highs: Sequence[Decimal],
    lows: Sequence[Decimal],
    closes: Sequence[Decimal],
    period: int,
) -> list[Decimal | None]:
    """Wilder ATR. Seed = mean of `TR_1..TR_period` at index `period` (needs `period + 1`
    candles); afterwards `ATR_t = (ATR_{t-1} * (period - 1) + TR_t) / period`.
    """
    _require_period(period, 1)
    result: list[Decimal | None] = [None] * len(closes)
    if len(closes) <= period:
        return result
    ranges = true_ranges(highs, lows, closes)
    with localcontext(_working_context()):
        state = sum(_present(ranges, 1, period + 1), _ZERO) / period
        result[period] = _quantize(state)
        for index in range(period + 1, len(closes)):
            current = ranges[index]
            if current is None:  # pragma: no cover - indices >= 1 always have a range
                raise ValueError("internal error: missing true range.")
            state = (state * (period - 1) + current) / period
            result[index] = _quantize(state)
    return result


def _directional_index(smoothed_dm: Decimal, smoothed_tr: Decimal) -> Decimal:
    if smoothed_tr == _ZERO:
        return _ZERO  # no range at all: documented neutral convention
    return _HUNDRED * smoothed_dm / smoothed_tr


def _dx(plus_di: Decimal, minus_di: Decimal) -> Decimal:
    total = plus_di + minus_di
    if total == _ZERO:
        return _ZERO  # no directional movement: documented neutral convention
    return _HUNDRED * abs(plus_di - minus_di) / total


def adx(
    highs: Sequence[Decimal],
    lows: Sequence[Decimal],
    closes: Sequence[Decimal],
    period: int,
) -> list[AdxValue | None]:
    """Wilder ADX with +DI/-DI. First value at index `2 * period - 1` (needs `2 * period`).

    - `+DM_t = H_t - H_{t-1}` if that exceeds both `L_{t-1} - L_t` and 0, else 0;
      `-DM_t = L_{t-1} - L_t` if that exceeds both `H_t - H_{t-1}` and 0, else 0.
    - TR, +DM and -DM are Wilder-smoothed: the seed is the sum of the first `period` values
      (indices 1..period), then `S_t = S_{t-1} - S_{t-1} / period + x_t`.
    - `DI = 100 * S(DM) / S(TR)` (0 when `S(TR) = 0`);
      `DX = 100 * |+DI - -DI| / (+DI + -DI)` (0 when the sum is 0).
    - ADX is seeded with the mean of the first `period` DX values (indices
      `period..2*period-1`), then `ADX_t = (ADX_{t-1} * (period - 1) + DX_t) / period`.
    """
    _require_period(period, 2)
    result: list[AdxValue | None] = [None] * len(closes)
    if len(closes) < 2 * period:
        return result
    ranges = true_ranges(highs, lows, closes)
    with localcontext(_working_context()):
        plus_dm: list[Decimal] = [_ZERO]
        minus_dm: list[Decimal] = [_ZERO]
        for index in range(1, len(closes)):
            up_move = highs[index] - highs[index - 1]
            down_move = lows[index - 1] - lows[index]
            plus_dm.append(up_move if up_move > down_move and up_move > _ZERO else _ZERO)
            minus_dm.append(down_move if down_move > up_move and down_move > _ZERO else _ZERO)

        smoothed_tr = sum(_present(ranges, 1, period + 1), _ZERO)
        smoothed_plus = sum(plus_dm[1 : period + 1], _ZERO)
        smoothed_minus = sum(minus_dm[1 : period + 1], _ZERO)
        plus_di = _directional_index(smoothed_plus, smoothed_tr)
        minus_di = _directional_index(smoothed_minus, smoothed_tr)
        dx_values: list[Decimal] = [_dx(plus_di, minus_di)]
        adx_state = _ZERO
        for index in range(period + 1, len(closes)):
            current_tr = ranges[index]
            if current_tr is None:  # pragma: no cover - indices >= 1 always have a range
                raise ValueError("internal error: missing true range.")
            smoothed_tr = smoothed_tr - smoothed_tr / period + current_tr
            smoothed_plus = smoothed_plus - smoothed_plus / period + plus_dm[index]
            smoothed_minus = smoothed_minus - smoothed_minus / period + minus_dm[index]
            plus_di = _directional_index(smoothed_plus, smoothed_tr)
            minus_di = _directional_index(smoothed_minus, smoothed_tr)
            dx_values.append(_dx(plus_di, minus_di))
            if index == 2 * period - 1:
                adx_state = sum(dx_values, _ZERO) / period
            elif index > 2 * period - 1:
                adx_state = (adx_state * (period - 1) + dx_values[-1]) / period
            else:
                continue
            result[index] = AdxValue(
                adx=_quantize(adx_state),
                plus_di=_quantize(plus_di),
                minus_di=_quantize(minus_di),
            )
    return result


def bollinger(
    values: Sequence[Decimal], period: int, multiplier: Decimal
) -> list[BollingerValue | None]:
    """Bollinger Bands. Middle = SMA(period); sigma = **population** standard deviation
    (divisor `period`) of the same window; upper/lower = middle +/- multiplier * sigma.

    First value at index `period - 1`. The lower band can be zero or negative on a very
    volatile window; it is reported as calculated.
    """
    _require_period(period, 2)
    if multiplier <= _ZERO:
        raise ValueError("multiplier must be positive.")
    result: list[BollingerValue | None] = [None] * len(values)
    with localcontext(_working_context()):
        for index in range(period - 1, len(values)):
            window = values[index - period + 1 : index + 1]
            middle = sum(window, _ZERO) / period
            variance = sum(((item - middle) * (item - middle) for item in window), _ZERO) / period
            offset = multiplier * variance.sqrt()
            result[index] = BollingerValue(
                middle=_quantize(middle),
                upper=_quantize(middle + offset),
                lower=_quantize(middle - offset),
            )
    return result
