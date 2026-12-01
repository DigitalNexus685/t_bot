"""Stage 4 feature derivation tests, cross-checked against independent exact references."""

from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction

import pytest

from tradingbot.indicators import AdxSpec, AtrSpec, EmaSpec, calculate_indicators
from tradingbot.regime import RegimeConfig, classify_regime
from tradingbot.regime.features import (
    REQUIRED_FEATURES,
    RegimeFeatures,
    build_features,
    collect_feature_values,
    missing_features,
)
from unit import regime_support as rs
from unit.indicator_reference import (
    ULP,
    frac,
    ref_adx,
    ref_atr,
    ref_ema,
    round_fraction,
)

TOLERANCE_ULPS = 12
RELATIVE_TOLERANCE = Decimal("1e-13")


def _expected(rows: Sequence[rs.Row], config: RegimeConfig) -> dict[str, Fraction]:
    highs = [frac(r[1]) for r in rows]
    lows = [frac(r[2]) for r in rows]
    closes = [frac(r[3]) for r in rows]
    ema_slow = ref_ema(closes, config.ema_slow_period)
    slow_now = ema_slow[-1]
    slow_then = ema_slow[-1 - config.slope_lookback]
    atr = ref_atr(highs, lows, closes, config.atr_period)
    fractions = [None if a is None else a / c for a, c in zip(atr, closes, strict=True)]
    window = fractions[-1 - config.baseline_lookback : -1]
    assert None not in window
    baseline = sum((f for f in window if f is not None), Fraction(0)) / config.baseline_lookback
    adx_row = ref_adx(highs, lows, closes, config.adx_period)[-1]
    latest_fraction = fractions[-1]
    assert slow_now is not None
    assert slow_then is not None
    assert adx_row is not None
    assert latest_fraction is not None
    return {
        "ema_slow": slow_now,
        "slow_slope": (slow_now - slow_then) / slow_then,
        "atr_fraction": latest_fraction,
        "atr_baseline": baseline,
        "atr_ratio": latest_fraction / baseline,
        "adx": adx_row[0],
        "plus_di": adx_row[1],
        "minus_di": adx_row[2],
    }


# Exact-rational recursions over hundreds of candles with non-terminating smoothing factors
# are slow, so the triangle-wave scenarios are checked with shorter windows and fewer candles.
_SMALL = RegimeConfig(
    ema_fast_period=5,
    ema_mid_period=10,
    ema_slow_period=30,
    slope_lookback=5,
    baseline_lookback=20,
    min_history_candles=100,
)


@pytest.mark.parametrize(
    ("rows", "config"),
    [
        (rs.uptrend_rows(), RegimeConfig()),
        (rs.downtrend_rows(), RegimeConfig()),
        (rs.range_rows(120), _SMALL),
        (rs.expansion_rows()[-120:], _SMALL),
    ],
    ids=["up", "down", "range", "expansion"],
)
def test_features_match_independent_exact_references(
    rows: list[rs.Row], config: RegimeConfig
) -> None:
    result = classify_regime(rs.snapshot_from_rows(rows), config)
    for name, expected in _expected(rows, config).items():
        got = result.indicators[name]
        want = round_fraction(expected)
        # Ratios and fractions divide 18-place indicator outputs, so they carry a relative
        # error of about 1e-18 / value; compare with a matching relative allowance.
        allowance = max(ULP * TOLERANCE_ULPS, abs(want) * RELATIVE_TOLERANCE)
        assert abs(got - want) <= allowance, f"{name}: {got} != {want}"


def test_close_is_the_latest_closed_candle() -> None:
    rows = rs.uptrend_rows()
    result = classify_regime(rs.snapshot_from_rows(rows))
    assert result.indicators["close"] == Decimal(rows[-1][3])


def test_slope_is_positive_for_rising_and_negative_for_falling_markets() -> None:
    assert classify_regime(rs.snapshot_from_rows(rs.uptrend_rows())).indicators["slow_slope"] > 0
    assert classify_regime(rs.snapshot_from_rows(rs.downtrend_rows())).indicators["slow_slope"] < 0


def test_slope_lookback_is_configurable() -> None:
    rows = rs.uptrend_rows()
    short = classify_regime(rs.snapshot_from_rows(rows), RegimeConfig(slope_lookback=5))
    long = classify_regime(rs.snapshot_from_rows(rows), RegimeConfig(slope_lookback=40))
    assert long.indicators["slow_slope"] > short.indicators["slow_slope"] > 0


def test_baseline_uses_only_candles_strictly_before_the_latest() -> None:
    calm = rs.triangle_rows(499)
    quiet_last = (*calm, ("100", "100.1", "99.9", "100"))
    wild_last = (*calm, ("100", "130", "70", "100"))
    quiet = classify_regime(rs.snapshot_from_rows(list(quiet_last)))
    wild = classify_regime(rs.snapshot_from_rows(list(wild_last)))
    assert quiet.indicators["atr_baseline"] == wild.indicators["atr_baseline"]
    assert wild.indicators["atr_fraction"] > quiet.indicators["atr_fraction"]


def test_baseline_window_length_follows_the_config() -> None:
    rows = rs.expansion_rows()
    short = classify_regime(rs.snapshot_from_rows(rows), RegimeConfig(baseline_lookback=5))
    long = classify_regime(rs.snapshot_from_rows(rows), RegimeConfig(baseline_lookback=200))
    # The last 5 candles are already wild, so a short baseline is much higher than a long one.
    assert short.indicators["atr_baseline"] > long.indicators["atr_baseline"]


def test_features_are_computed_without_future_values() -> None:
    rows = rs.uptrend_rows(520)
    full = classify_regime(rs.snapshot_from_rows(rows[:450]))
    again = classify_regime(rs.snapshot_from_rows(list(rows[:450])))
    assert full.indicators == again.indicators
    longer = classify_regime(rs.snapshot_from_rows(rows))
    assert longer.indicators["close"] != full.indicators["close"]


# --------------------------------------------------------------------------- build / missing


def _complete() -> dict[str, Decimal]:
    return {name: Decimal(1) for name in REQUIRED_FEATURES}


def test_complete_values_build_features_with_optional_ratio() -> None:
    features = build_features(_complete())
    assert isinstance(features, RegimeFeatures)
    assert features.atr_ratio is None
    with_ratio = build_features({**_complete(), "atr_ratio": Decimal("1.2")})
    assert with_ratio is not None
    assert with_ratio.atr_ratio == Decimal("1.2")


@pytest.mark.parametrize("name", REQUIRED_FEATURES)
def test_any_missing_required_feature_prevents_building(name: str) -> None:
    values = _complete()
    del values[name]
    assert build_features(values) is None
    assert missing_features(values) == (name,)


def test_missing_features_reports_in_canonical_order() -> None:
    assert missing_features({}) == REQUIRED_FEATURES
    assert missing_features(_complete()) == ()


def test_features_model_is_frozen() -> None:
    features = build_features(_complete())
    assert features is not None
    with pytest.raises(ValueError, match="frozen"):
        features.adx = Decimal(5)  # type: ignore[misc]


# --------------------------------------------------------------------------- partial availability


def _values_for(count: int, config: RegimeConfig) -> dict[str, Decimal]:
    candles = rs.candles_for(rs.uptrend_rows(count))
    ema_fast, ema_mid, ema_slow, adx, atr = calculate_indicators(
        candles,
        [
            EmaSpec(period=config.ema_fast_period),
            EmaSpec(period=config.ema_mid_period),
            EmaSpec(period=config.ema_slow_period),
            AdxSpec(period=config.adx_period),
            AtrSpec(period=config.atr_period),
        ],
    )
    return collect_feature_values(candles, ema_fast, ema_mid, ema_slow, adx, atr, config)


def test_unavailable_inputs_leave_features_absent_instead_of_defaulted() -> None:
    # 5 candles: only the close and the fast EMA(5) exist; every other window is warming up.
    assert set(_values_for(5, _SMALL)) == {"close", "ema_fast"}

    # 20 candles: ATR exists, but the slow EMA and the 20-candle baseline window do not.
    twenty = _values_for(20, _SMALL)
    assert {"atr", "atr_fraction"} <= set(twenty)
    assert not {"ema_slow", "slow_slope", "atr_baseline", "atr_ratio"} & set(twenty)

    # 30 candles: the slow EMA has just started, so a 5-candle slope reference is missing, and
    # the baseline window still reaches back into the ATR warm-up.
    thirty = _values_for(30, _SMALL)
    assert "ema_slow" in thirty
    assert not {"slow_slope", "atr_baseline", "atr_ratio"} & set(thirty)
    assert missing_features(thirty) == ("slow_slope", "atr_baseline")
    assert build_features(thirty) is None


def test_features_become_available_once_every_window_is_filled() -> None:
    values = _values_for(_SMALL.required_candles, _SMALL)
    assert missing_features(values) == ()
    assert build_features(values) is not None
