"""Stage 3 indicator math tests.

Expected values come from (a) hand-derived worked examples and (b) exact `Fraction` reference
implementations in `indicator_reference.py` that use different algebraic forms from the engine.
"""

from collections.abc import Sequence
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from typing import Any

import pytest

from tradingbot.domain import Candle
from tradingbot.indicators import (
    AdxSpec,
    AtrSpec,
    BollingerSpec,
    EmaSpec,
    IndicatorNotReadyError,
    IndicatorSeries,
    IndicatorSpec,
    IndicatorStatus,
    RsiSpec,
    SmaSpec,
    calculate_indicator,
    calculations,
)
from unit.indicator_reference import (
    ULP,
    assert_matches,
    candles_from_closes,
    candles_from_ohlc,
    frac,
    lcg_ohlc,
    ref_adx,
    ref_atr,
    ref_bollinger,
    ref_ema,
    ref_rsi,
    ref_sma,
)

ALL_SPECS: list[IndicatorSpec] = [
    SmaSpec(period=5),
    EmaSpec(period=5),
    RsiSpec(period=5),
    AtrSpec(period=5),
    AdxSpec(period=5),
    BollingerSpec(period=5, multiplier=Decimal(2)),
]


def values_of(series: IndicatorSeries, name: str = "value") -> list[Decimal | None]:
    return [point.values[name] if point.is_ready else None for point in series.points]


def calc(candles: Sequence[Candle], spec: IndicatorSpec) -> IndicatorSeries:
    return calculate_indicator(candles, spec)


@pytest.fixture(scope="module")
def walk() -> list[Candle]:
    return candles_from_ohlc(lcg_ohlc(150))


def closes_of(candles: Sequence[Candle]) -> list[Fraction]:
    return [frac(candle.close) for candle in candles]


def highs_of(candles: Sequence[Candle]) -> list[Fraction]:
    return [frac(candle.high) for candle in candles]


def lows_of(candles: Sequence[Candle]) -> list[Fraction]:
    return [frac(candle.low) for candle in candles]


def d(*values: str) -> list[Decimal]:
    return [Decimal(value) for value in values]


# --------------------------------------------------------------------------- SMA


def test_sma_hand_computed() -> None:
    series = calc(candles_from_closes(["10", "11", "12", "13", "14"]), SmaSpec(period=3))
    assert values_of(series) == [None, None, Decimal(11), Decimal(12), Decimal(13)]


def test_sma_period_one_equals_close() -> None:
    candles = candles_from_closes(["10.5", "11.25", "9"])
    assert values_of(calc(candles, SmaSpec(period=1))) == d("10.5", "11.25", "9")


@pytest.mark.parametrize("period", [2, 5, 20])
def test_sma_matches_exact_reference(walk: list[Candle], period: int) -> None:
    assert_matches(
        values_of(calc(walk, SmaSpec(period=period))), ref_sma(closes_of(walk), period), ulps=0
    )


def test_sma_rounds_half_even_to_eighteen_places() -> None:
    series = calc(candles_from_closes(["100.1", "100.2", "100.4"]), SmaSpec(period=3))
    latest = series.latest.values["value"]
    assert latest == Decimal("100.233333333333333333")
    assert latest.as_tuple().exponent == -18


def test_sma_has_no_binary_float_error() -> None:
    # Ten times 0.1 is exactly 0.1 in Decimal; in binary floating point it is not.
    series = calc(candles_from_closes(["0.1"] * 10), SmaSpec(period=10))
    assert series.latest.values["value"] == Decimal("0.1")


# --------------------------------------------------------------------------- EMA


def test_ema_hand_computed_with_sma_seed() -> None:
    # alpha = 2 / (3 + 1) = 0.5; seed = SMA(2, 4, 6) = 4.
    series = calc(candles_from_closes(["2", "4", "6", "8", "10"]), EmaSpec(period=3))
    assert values_of(series) == [None, None, Decimal(4), Decimal(6), Decimal(8)]


def test_ema_period_one_equals_close() -> None:
    candles = candles_from_closes(["10.5", "11.25", "9"])
    assert values_of(calc(candles, EmaSpec(period=1))) == d("10.5", "11.25", "9")


@pytest.mark.parametrize("period", [2, 5, 20])
def test_ema_matches_exact_reference(walk: list[Candle], period: int) -> None:
    assert_matches(values_of(calc(walk, EmaSpec(period=period))), ref_ema(closes_of(walk), period))


# --------------------------------------------------------------------------- RSI


def test_rsi_hand_computed() -> None:
    # Changes +1, -1, +2 with period 2: seed AG = AL = 0.5 -> 50;
    # then AG = (0.5 + 2) / 2 = 1.25, AL = (0.5 + 0) / 2 = 0.25 -> 100 * 1.25 / 1.5.
    series = calc(candles_from_closes(["10", "11", "10", "12"]), RsiSpec(period=2))
    assert values_of(series) == [None, None, Decimal(50), Decimal("83.333333333333333333")]


@pytest.mark.parametrize("period", [2, 14])
def test_rsi_matches_exact_reference(walk: list[Candle], period: int) -> None:
    assert_matches(values_of(calc(walk, RsiSpec(period=period))), ref_rsi(closes_of(walk), period))


def test_rsi_zero_losses_is_exactly_100() -> None:
    series = calc(candles_from_closes([str(10 + i) for i in range(10)]), RsiSpec(period=3))
    assert values_of(series)[3:] == [Decimal(100)] * 7


def test_rsi_zero_gains_is_exactly_zero_but_ready() -> None:
    series = calc(candles_from_closes([str(50 - i) for i in range(10)]), RsiSpec(period=3))
    assert values_of(series)[3:] == [Decimal(0)] * 7
    assert all(point.status is IndicatorStatus.READY for point in series.points[3:])


def test_rsi_flat_prices_use_documented_neutral_value() -> None:
    series = calc(candles_from_closes(["25"] * 8), RsiSpec(period=3))
    assert values_of(series) == [None, None, None] + [Decimal(50)] * 5


def test_rsi_is_always_within_bounds(walk: list[Candle]) -> None:
    for period in (2, 7, 14):
        ready = [v for v in values_of(calc(walk, RsiSpec(period=period))) if v is not None]
        assert ready
        assert all(Decimal(0) <= value <= Decimal(100) for value in ready)


# --------------------------------------------------------------------------- ATR


def _atr_rows() -> list[tuple[str, str, str, str]]:
    # (open, high, low, close); the third candle gaps up so TR must use the previous close.
    return [
        ("9", "11", "9", "10"),
        ("10", "12", "10", "11"),  # TR = max(2, |12-10|, |10-10|) = 2
        ("15", "16", "14", "15"),  # TR = max(2, |16-11|, |14-11|) = 5
        ("15", "15.5", "14.5", "15"),  # TR = max(1, 0.5, 0.5) = 1
    ]


def test_atr_hand_computed_including_gap() -> None:
    series = calc(candles_from_ohlc(_atr_rows()), AtrSpec(period=2))
    # Seed = (2 + 5) / 2 = 3.5; next = (3.5 * 1 + 1) / 2 = 2.25.
    assert values_of(series) == [None, None, Decimal("3.5"), Decimal("2.25")]


@pytest.mark.parametrize("period", [1, 2, 14])
def test_atr_matches_exact_reference(walk: list[Candle], period: int) -> None:
    expected = ref_atr(highs_of(walk), lows_of(walk), closes_of(walk), period)
    assert_matches(values_of(calc(walk, AtrSpec(period=period))), expected)


def test_atr_is_non_negative_and_zero_range_is_ready_zero() -> None:
    flat = candles_from_ohlc([("50", "50", "50", "50")] * 6)
    series = calc(flat, AtrSpec(period=3))
    assert values_of(series) == [None, None, None] + [Decimal(0)] * 3
    assert series.latest.status is IndicatorStatus.READY


def test_atr_non_negative_on_random_walk(walk: list[Candle]) -> None:
    ready = [v for v in values_of(calc(walk, AtrSpec(period=14))) if v is not None]
    assert ready
    assert all(value >= 0 for value in ready)


# --------------------------------------------------------------------------- ADX


def _adx_rows() -> list[tuple[str, str, str, str]]:
    return [
        ("9", "10", "8", "9"),
        ("11", "12", "9", "11"),  # TR 3, +DM 2, -DM 0
        ("12", "13", "10", "12"),  # TR 3, +DM 1, -DM 0
        ("10", "11", "9", "10"),  # TR 3, +DM 0, -DM 1
    ]


def test_adx_hand_computed() -> None:
    # period 2. Seed sums over candles 1-2: TR 6, +DM 3, -DM 0 -> +DI 50, -DI 0, DX 100.
    # Candle 3: S(TR) = 6 - 3 + 3 = 6, S(+DM) = 3 - 1.5 + 0 = 1.5, S(-DM) = 0 - 0 + 1 = 1
    # -> +DI 25, -DI 50/3, DX = 100 * (25 - 50/3) / (25 + 50/3) = 20. ADX = (100 + 20) / 2 = 60.
    series = calc(candles_from_ohlc(_adx_rows()), AdxSpec(period=2))
    assert values_of(series, "adx") == [None, None, None, Decimal(60)]
    assert values_of(series, "plus_di") == [None, None, None, Decimal(25)]
    assert values_of(series, "minus_di") == [None, None, None, Decimal("16.666666666666666667")]


@pytest.mark.parametrize("period", [2, 5, 14])
def test_adx_matches_exact_reference(walk: list[Candle], period: int) -> None:
    expected = ref_adx(highs_of(walk), lows_of(walk), closes_of(walk), period)
    series = calc(walk, AdxSpec(period=period))
    for position, name in enumerate(("adx", "plus_di", "minus_di")):
        assert_matches(
            values_of(series, name),
            [None if row is None else row[position] for row in expected],
            ulps=2,
        )


def test_adx_first_value_is_at_two_periods_minus_one(walk: list[Candle]) -> None:
    series = calc(walk[:28], AdxSpec(period=14))
    assert series.warmup_candles == 27
    assert [point.is_ready for point in series.points].index(True) == 27
    assert all(not point.is_ready for point in calc(walk[:27], AdxSpec(period=14)).points)


def test_adx_pure_uptrend_is_exactly_100_with_zero_minus_di() -> None:
    rows = [(str(10 + i), str(11 + i), str(9 + i), str(10 + i)) for i in range(12)]
    series = calc(candles_from_ohlc(rows), AdxSpec(period=3))
    assert values_of(series, "adx")[5:] == [Decimal(100)] * 7
    assert values_of(series, "minus_di")[5:] == [Decimal(0)] * 7
    assert all(v is not None and v > 0 for v in values_of(series, "plus_di")[5:])


def test_adx_zero_range_uses_neutral_zero_and_stays_ready() -> None:
    series = calc(candles_from_ohlc([("50", "50", "50", "50")] * 8), AdxSpec(period=3))
    for name in ("adx", "plus_di", "minus_di"):
        assert values_of(series, name)[5:] == [Decimal(0)] * 3
    assert series.latest.status is IndicatorStatus.READY


def test_adx_outputs_are_bounded(walk: list[Candle]) -> None:
    series = calc(walk, AdxSpec(period=14))
    for name in ("adx", "plus_di", "minus_di"):
        ready = [v for v in values_of(series, name) if v is not None]
        assert ready
        assert all(Decimal(0) <= value <= Decimal(100) for value in ready)
    assert all(
        point.values["plus_di"] + point.values["minus_di"] <= Decimal(100) + ULP
        for point in series.ready_points
    )


# --------------------------------------------------------------------------- Bollinger


def test_bollinger_hand_computed_population_sigma() -> None:
    candles = candles_from_closes(["100", "102"])
    wide = calc(candles, BollingerSpec(period=2, multiplier=Decimal(2)))
    assert wide.latest.values["middle"] == Decimal(101)
    assert wide.latest.values["upper"] == Decimal(103)
    assert wide.latest.values["lower"] == Decimal(99)
    # Population sigma is 1; a sample (n-1) sigma would give 1.414... and fail this.
    narrow = calc(candles, BollingerSpec(period=2, multiplier=Decimal(1)))
    assert narrow.latest.values["upper"] == Decimal(102)
    assert narrow.latest.values["lower"] == Decimal(100)
    assert values_of(wide, "middle")[0] is None


def test_bollinger_matches_known_constant() -> None:
    # sigma of (1, 2, 3) is sqrt(2/3) = 0.81649658092772603273...
    series = calc(
        candles_from_closes(["1", "2", "3"]),
        BollingerSpec(period=3, multiplier=Decimal(1)),
    )
    assert series.latest.values["middle"] == Decimal(2)
    assert series.latest.values["upper"] == Decimal("2.816496580927726033")
    assert series.latest.values["lower"] == Decimal("1.183503419072273967")


@pytest.mark.parametrize(("period", "multiplier"), [(2, "1"), (5, "2"), (20, "2.5")])
def test_bollinger_matches_exact_reference(
    walk: list[Candle], period: int, multiplier: str
) -> None:
    series = calc(walk, BollingerSpec(period=period, multiplier=Decimal(multiplier)))
    expected = ref_bollinger(closes_of(walk), period, frac(multiplier))
    for position, name in enumerate(("middle", "upper", "lower")):
        assert_matches(
            values_of(series, name),
            [None if row is None else row[position] for row in expected],
        )


def test_bollinger_constant_prices_collapse_to_the_mean() -> None:
    series = calc(candles_from_closes(["42.5"] * 6), BollingerSpec(period=4, multiplier=Decimal(3)))
    for name in ("middle", "upper", "lower"):
        assert values_of(series, name)[3:] == [Decimal("42.5")] * 3


def test_bollinger_band_ordering(walk: list[Candle]) -> None:
    series = calc(walk, BollingerSpec(period=20, multiplier=Decimal(2)))
    for point in series.ready_points:
        assert point.values["lower"] <= point.values["middle"] <= point.values["upper"]


# --------------------------------------------------------------------------- shared behaviour


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_warmup_boundary_for_every_indicator(walk: list[Candle], spec: Any) -> None:
    exact = calc(walk[: spec.min_candles], spec)
    assert [point.is_ready for point in exact.points] == [False] * (spec.min_candles - 1) + [True]
    short = calc(walk[: spec.min_candles - 1], spec)
    assert all(point.status is IndicatorStatus.WARMUP for point in short.points)
    assert all(len(point.values) == 0 for point in short.points)
    with pytest.raises(IndicatorNotReadyError, match="warm-up"):
        short.require_latest_ready()


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_single_candle_never_produces_values_for_multi_candle_indicators(
    walk: list[Candle], spec: Any
) -> None:
    assert not calc(walk[:1], spec).latest.is_ready


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_output_values_use_fixed_eighteen_place_scale(walk: list[Candle], spec: Any) -> None:
    for point in calc(walk, spec).ready_points:
        for value in point.values.values():
            assert value.as_tuple().exponent == -18


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_results_are_deterministic_and_do_not_mutate_input(walk: list[Candle], spec: Any) -> None:
    snapshot_before = list(walk)
    first = calc(walk, spec)
    second = calc(walk, spec)
    assert first == second
    assert first.model_dump_json() == second.model_dump_json()
    assert walk == snapshot_before


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_results_do_not_depend_on_ambient_decimal_context(walk: list[Candle], spec: Any) -> None:
    baseline = calc(walk, spec)
    with localcontext(Context(prec=5)):
        constrained = calc(walk, spec)
    assert constrained == baseline


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_series_aligned_one_to_one_with_candles(walk: list[Candle], spec: Any) -> None:
    series = calc(walk, spec)
    assert [point.open_time for point in series.points] == [c.open_time for c in walk]
    assert series.symbol == walk[0].symbol
    assert series.timeframe == walk[0].timeframe
    assert series.latest_as_of == walk[-1].close_time


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_value_at_index_ignores_later_candles(walk: list[Candle], spec: Any) -> None:
    """No look-ahead: a truncated series reproduces the prefix of the full series."""
    full = calc(walk, spec)
    for cut in (spec.min_candles, spec.min_candles + 7, 100):
        assert calc(walk[:cut], spec).points == full.points[:cut]


@pytest.mark.parametrize("spec", ALL_SPECS, ids=lambda spec: spec.indicator)
def test_series_json_round_trip(walk: list[Candle], spec: Any) -> None:
    series = calc(walk[:60], spec)
    assert IndicatorSeries.model_validate_json(series.model_dump_json()) == series


def test_pure_calculation_functions_reject_bad_periods() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        calculations.rsi(d("1", "2", "3"), 1)
    with pytest.raises(ValueError, match="at least 1"):
        calculations.sma(d("1"), 0)
    with pytest.raises(ValueError, match="multiplier must be positive"):
        calculations.bollinger(d("1", "2"), 2, Decimal(0))
