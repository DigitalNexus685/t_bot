"""Derive regime features from Stage 3 indicator series (no indicator is recomputed here).

Every feature is read at the latest closed candle `t` or from candles strictly before it.
A feature whose inputs are not all available is *absent*; it is never defaulted to zero.
"""

from collections.abc import Sequence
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

from pydantic import BaseModel, ConfigDict

from tradingbot.domain import Candle
from tradingbot.indicators import IndicatorSeries
from tradingbot.regime.config import RegimeConfig

FEATURE_SCALE: Final[int] = 18
_QUANTUM: Final[Decimal] = Decimal(1).scaleb(-FEATURE_SCALE)
_ZERO: Final[Decimal] = Decimal(0)
_VALUE: Final[str] = "value"

CLOSE: Final[str] = "close"
EMA_FAST: Final[str] = "ema_fast"
EMA_MID: Final[str] = "ema_mid"
EMA_SLOW: Final[str] = "ema_slow"
ADX: Final[str] = "adx"
PLUS_DI: Final[str] = "plus_di"
MINUS_DI: Final[str] = "minus_di"
ATR: Final[str] = "atr"
ATR_FRACTION: Final[str] = "atr_fraction"
SLOW_SLOPE: Final[str] = "slow_slope"
ATR_BASELINE: Final[str] = "atr_baseline"
ATR_RATIO: Final[str] = "atr_ratio"

REQUIRED_FEATURES: Final[tuple[str, ...]] = (
    CLOSE,
    EMA_FAST,
    EMA_MID,
    EMA_SLOW,
    ADX,
    PLUS_DI,
    MINUS_DI,
    ATR,
    ATR_FRACTION,
    SLOW_SLOPE,
    ATR_BASELINE,
)
"""Features that must be available for any rule to run. `atr_ratio` is optional (see below)."""


class RegimeFeatures(BaseModel):
    """Complete feature set at the latest closed candle (all values exact `Decimal`).

    `atr_ratio` is `atr_fraction / atr_baseline` and is `None` only when the baseline is
    exactly zero (the ratio is undefined; expansion is then decided without a division).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    close: Decimal
    ema_fast: Decimal
    ema_mid: Decimal
    ema_slow: Decimal
    adx: Decimal
    plus_di: Decimal
    minus_di: Decimal
    atr: Decimal
    atr_fraction: Decimal
    slow_slope: Decimal
    atr_baseline: Decimal
    atr_ratio: Decimal | None


def _context() -> Context:
    return Context(
        prec=100,
        rounding=ROUND_HALF_EVEN,
        Emin=-999,
        Emax=999,
        traps=[InvalidOperation, DivisionByZero, Overflow, Underflow],
    )


def _scalar(series: IndicatorSeries, index: int, name: str = _VALUE) -> Decimal | None:
    point = series.points[index]
    return point.values[name] if point.is_ready else None


def _latest_values(
    values: dict[str, Decimal],
    series: IndicatorSeries,
    key: str,
    name: str = _VALUE,
) -> None:
    value = _scalar(series, -1, name)
    if value is not None:
        values[key] = value


def collect_feature_values(
    candles: Sequence[Candle],
    ema_fast: IndicatorSeries,
    ema_mid: IndicatorSeries,
    ema_slow: IndicatorSeries,
    adx: IndicatorSeries,
    atr: IndicatorSeries,
    config: RegimeConfig,
) -> dict[str, Decimal]:
    """Return every feature that is available; unavailable features are simply absent."""
    values: dict[str, Decimal] = {}
    latest_close = candles[-1].close
    values[CLOSE] = latest_close
    _latest_values(values, ema_fast, EMA_FAST)
    _latest_values(values, ema_mid, EMA_MID)
    _latest_values(values, ema_slow, EMA_SLOW)
    _latest_values(values, adx, ADX, "adx")
    _latest_values(values, adx, PLUS_DI, "plus_di")
    _latest_values(values, adx, MINUS_DI, "minus_di")
    _latest_values(values, atr, ATR)

    with localcontext(_context()):
        _add_slope(values, ema_slow, config)
        _add_volatility(values, candles, atr, config, latest_close)
    return values


def _add_slope(values: dict[str, Decimal], ema_slow: IndicatorSeries, config: RegimeConfig) -> None:
    lookback = config.slope_lookback
    if len(ema_slow.points) <= lookback:
        return
    current = _scalar(ema_slow, -1)
    reference = _scalar(ema_slow, -1 - lookback)
    if current is None or reference is None or reference == _ZERO:
        return
    values[SLOW_SLOPE] = ((current - reference) / reference).quantize(_QUANTUM)


def _add_volatility(
    values: dict[str, Decimal],
    candles: Sequence[Candle],
    atr: IndicatorSeries,
    config: RegimeConfig,
    latest_close: Decimal,
) -> None:
    latest_atr = _scalar(atr, -1)
    if latest_atr is None:
        return
    fraction = (latest_atr / latest_close).quantize(_QUANTUM)
    values[ATR_FRACTION] = fraction

    window = config.baseline_lookback
    if len(atr.points) <= window:
        return
    fractions: list[Decimal] = []
    for offset in range(-1 - window, -1):
        prior_atr = _scalar(atr, offset)
        if prior_atr is None:
            return  # an incomplete baseline window is never substituted
        fractions.append(prior_atr / candles[offset].close)
    baseline = (sum(fractions, _ZERO) / window).quantize(_QUANTUM)
    values[ATR_BASELINE] = baseline
    if baseline != _ZERO:
        values[ATR_RATIO] = (fraction / baseline).quantize(_QUANTUM)


def build_features(values: dict[str, Decimal]) -> RegimeFeatures | None:
    """Return the complete feature set, or `None` if any required feature is absent."""
    if any(name not in values for name in REQUIRED_FEATURES):
        return None
    return RegimeFeatures(
        close=values[CLOSE],
        ema_fast=values[EMA_FAST],
        ema_mid=values[EMA_MID],
        ema_slow=values[EMA_SLOW],
        adx=values[ADX],
        plus_di=values[PLUS_DI],
        minus_di=values[MINUS_DI],
        atr=values[ATR],
        atr_fraction=values[ATR_FRACTION],
        slow_slope=values[SLOW_SLOPE],
        atr_baseline=values[ATR_BASELINE],
        atr_ratio=values.get(ATR_RATIO),
    )


def missing_features(values: dict[str, Decimal]) -> tuple[str, ...]:
    """Names of required features absent from `values`, in canonical order."""
    return tuple(name for name in REQUIRED_FEATURES if name not in values)
