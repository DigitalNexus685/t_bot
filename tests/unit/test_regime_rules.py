"""Stage 4 pure rule tests: boundaries, conflicts and precedence (no indicators involved)."""

from decimal import Decimal
from itertools import permutations
from typing import Any

import pytest

from tradingbot.domain import Regime
from tradingbot.regime import (
    RegimeConfig,
    RegimeReason,
    RuleGroup,
    TrendEvidence,
    VolatilityEvidence,
)
from tradingbot.regime.features import RegimeFeatures
from tradingbot.regime.rules import (
    VolatilityAssessment,
    assess_trend,
    assess_volatility,
    range_conditions_met,
    resolve_regime,
)

CONFIG = RegimeConfig()
ULP = Decimal("0.000000000000000001")
D = Decimal


def feats(**overrides: Any) -> RegimeFeatures:
    """A clean, calm, textbook uptrend; every test changes only what it examines."""
    base: dict[str, Any] = {
        "close": D(110),
        "ema_fast": D(108),
        "ema_mid": D(105),
        "ema_slow": D(100),
        "adx": D(40),
        "plus_di": D(30),
        "minus_di": D(10),
        "atr": D("1.1"),
        "atr_fraction": D("0.01"),
        "slow_slope": D("0.01"),
        "atr_baseline": D("0.01"),
        "atr_ratio": D(1),
    }
    base.update(overrides)
    return RegimeFeatures(**base)


def range_feats(**overrides: Any) -> RegimeFeatures:
    """Quiet, directionless market: weak ADX, flat slope, tight EMAs."""
    base: dict[str, Any] = {
        "close": D(100),
        "ema_fast": D("100.2"),
        "ema_mid": D("100.1"),
        "ema_slow": D("100"),
        "adx": D(12),
        "plus_di": D(15),
        "minus_di": D(14),
        "slow_slope": D("0.0001"),
    }
    base.update(overrides)
    return feats(**base)


def classify(features: RegimeFeatures, config: RegimeConfig = CONFIG) -> Any:
    volatility = assess_volatility(features, config)
    trend = assess_trend(features, config)
    return resolve_regime(features, volatility, trend, config)


# --------------------------------------------------------------------------- volatility


@pytest.mark.parametrize(
    ("fraction", "high"),
    [
        (D("0.03"), True),
        (D("0.03") + ULP, True),
        (D("0.03") - ULP, False),
        (D("0.0299"), False),
        (D(0), False),
    ],
)
def test_high_volatility_threshold_is_inclusive(fraction: Decimal, high: bool) -> None:
    assert assess_volatility(feats(atr_fraction=fraction), CONFIG).high is high


@pytest.mark.parametrize(
    ("fraction", "expanding"),
    [
        (D("0.015"), True),  # exactly 1.5 x baseline 0.01
        (D("0.015") + ULP, True),
        (D("0.015") - ULP, False),
        (D("0.01"), False),
        (D(0), False),
    ],
)
def test_expansion_ratio_boundary_is_inclusive(fraction: Decimal, expanding: bool) -> None:
    assert assess_volatility(feats(atr_fraction=fraction), CONFIG).expanding is expanding


def test_expansion_uses_the_configured_ratio() -> None:
    config = RegimeConfig(expansion_ratio="2")
    assert not assess_volatility(feats(atr_fraction=D("0.0199")), config).expanding
    assert assess_volatility(feats(atr_fraction=D("0.02")), config).expanding


def test_zero_baseline_is_defined_without_division() -> None:
    flat = feats(atr_fraction=D(0), atr_baseline=D(0), atr_ratio=None)
    assert not assess_volatility(flat, CONFIG).expanding
    waking = feats(atr_fraction=D("0.0001"), atr_baseline=D(0), atr_ratio=None)
    assert assess_volatility(waking, CONFIG).expanding


@pytest.mark.parametrize(
    ("high", "expanding", "evidence"),
    [
        (True, True, VolatilityEvidence.HIGH),
        (True, False, VolatilityEvidence.HIGH),
        (False, True, VolatilityEvidence.EXPANDING),
        (False, False, VolatilityEvidence.NORMAL),
    ],
)
def test_volatility_evidence_reports_the_most_severe_condition(
    high: bool, expanding: bool, evidence: VolatilityEvidence
) -> None:
    assert VolatilityAssessment(high=high, expanding=expanding).evidence is evidence


# --------------------------------------------------------------------------- trend


def test_clean_uptrend_and_downtrend_are_detected() -> None:
    assert assess_trend(feats(), CONFIG).evidence is TrendEvidence.UP
    down = feats(
        close=D(90),
        ema_fast=D(92),
        ema_mid=D(95),
        ema_slow=D(100),
        plus_di=D(10),
        minus_di=D(30),
        slow_slope=D("-0.01"),
    )
    assert assess_trend(down, CONFIG).evidence is TrendEvidence.DOWN


@pytest.mark.parametrize(
    ("adx", "evidence"),
    [
        (D(25), TrendEvidence.UP),
        (D(25) + ULP, TrendEvidence.UP),
        (D(25) - ULP, TrendEvidence.NONE),
        (D(0), TrendEvidence.NONE),
    ],
)
def test_adx_trend_threshold_is_inclusive(adx: Decimal, evidence: TrendEvidence) -> None:
    assert assess_trend(feats(adx=adx), CONFIG).evidence is evidence


@pytest.mark.parametrize(
    ("slope", "evidence"),
    [
        (D("0.002"), TrendEvidence.UP),
        (D("0.002") - ULP, TrendEvidence.CONFLICTING),
        (D(0), TrendEvidence.CONFLICTING),
        (D("-0.002"), TrendEvidence.CONFLICTING),
    ],
)
def test_slope_threshold_is_inclusive_for_uptrend(slope: Decimal, evidence: TrendEvidence) -> None:
    assert assess_trend(feats(slow_slope=slope), CONFIG).evidence is evidence


def test_slope_threshold_is_inclusive_for_downtrend() -> None:
    down = {
        "close": D(90),
        "ema_fast": D(92),
        "ema_mid": D(95),
        "ema_slow": D(100),
        "plus_di": D(10),
        "minus_di": D(30),
    }
    assert (
        assess_trend(feats(**down, slow_slope=D("-0.002")), CONFIG).evidence is TrendEvidence.DOWN
    )
    at_edge = feats(**down, slow_slope=D("-0.002") + ULP)
    assert assess_trend(at_edge, CONFIG).evidence is TrendEvidence.CONFLICTING


@pytest.mark.parametrize(
    "broken",
    [
        {"ema_fast": D(105)},  # fast == mid (strict inequality)
        {"ema_fast": D(104)},  # fast below mid
        {"ema_mid": D(100)},  # mid == slow
        {"ema_slow": D(106)},  # slow above mid
        {"plus_di": D(10)},  # +DI == -DI
        {"plus_di": D(5)},  # -DI dominates
        {"close": D(105)},  # close == mid
        {"close": D(104)},  # close below mid
        {"slow_slope": D("0.0019")},  # slope below threshold
    ],
    ids=[
        "fast_eq_mid",
        "fast_lt_mid",
        "mid_eq_slow",
        "slow_gt_mid",
        "di_equal",
        "di_reversed",
        "close_eq_mid",
        "close_lt_mid",
        "weak_slope",
    ],
)
def test_any_single_disagreeing_condition_is_conflicting_evidence(broken: dict[str, Any]) -> None:
    trend = assess_trend(feats(**broken), CONFIG)
    assert trend.evidence is TrendEvidence.CONFLICTING
    assert trend.strength_sufficient


def test_strength_bands() -> None:
    weak = assess_trend(feats(adx=D(20)), CONFIG)
    assert (weak.strength_weak, weak.strength_sufficient) == (True, False)
    gray = assess_trend(feats(adx=D(20) + ULP), CONFIG)
    assert (gray.strength_weak, gray.strength_sufficient) == (False, False)
    strong = assess_trend(feats(adx=D(25)), CONFIG)
    assert (strong.strength_weak, strong.strength_sufficient) == (False, True)


def test_trend_thresholds_are_configurable() -> None:
    strict = RegimeConfig(trend_adx_threshold="45", range_adx_max="30")
    assert assess_trend(feats(adx=D(40)), strict).evidence is TrendEvidence.NONE
    assert assess_trend(feats(adx=D(45)), strict).evidence is TrendEvidence.UP


# --------------------------------------------------------------------------- range


def test_range_conditions_hold_for_quiet_directionless_market() -> None:
    features = range_feats()
    assert range_conditions_met(features, assess_trend(features, CONFIG), CONFIG)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"adx": D(20)}, True),
        ({"adx": D(20) + ULP}, False),
        ({"slow_slope": D("0.0005")}, True),
        ({"slow_slope": D("-0.0005")}, True),
        ({"slow_slope": D("0.0005") + ULP}, False),
        ({"slow_slope": D("-0.0005") - ULP}, False),
        ({"ema_fast": D("101")}, True),  # spread 1.0 == 1% of close 100
        ({"ema_fast": D("101") + ULP}, False),
        ({"ema_fast": D("99")}, True),
        ({"ema_fast": D("99") - ULP}, False),
    ],
)
def test_range_boundaries_are_inclusive(overrides: dict[str, Any], expected: bool) -> None:
    features = range_feats(**overrides)
    assert range_conditions_met(features, assess_trend(features, CONFIG), CONFIG) is expected


# --------------------------------------------------------------------------- resolution


def test_each_regime_can_be_resolved() -> None:
    assert classify(feats()).regime is Regime.UPTREND
    assert classify(range_feats()).regime is Regime.RANGE
    assert classify(feats(atr_fraction=D("0.02"))).regime is Regime.EXPANSION
    assert classify(feats(atr_fraction=D("0.03"), atr_baseline=D("0.03"))).regime is (
        Regime.HIGH_VOLATILITY
    )
    assert classify(feats(adx=D(22))).regime is Regime.UNKNOWN


def test_uptrend_reasons() -> None:
    assert classify(feats()).reasons == (
        RegimeReason.TREND_ALIGNMENT_CONFIRMED,
        RegimeReason.TREND_STRENGTH_SUFFICIENT,
        RegimeReason.VOLATILITY_WITHIN_LIMITS,
    )


def test_range_reasons() -> None:
    assert classify(range_feats()).reasons == (
        RegimeReason.RANGE_CONDITIONS_MET,
        RegimeReason.TREND_STRENGTH_WEAK,
        RegimeReason.VOLATILITY_WITHIN_LIMITS,
    )


def test_high_volatility_and_expansion_reasons() -> None:
    high = classify(feats(atr_fraction=D("0.04"), atr_baseline=D("0.04")))
    assert high.reasons == (RegimeReason.VOLATILITY_ABOVE_THRESHOLD,)
    both = classify(feats(atr_fraction=D("0.04")))
    assert both.regime is Regime.HIGH_VOLATILITY
    assert both.reasons == (
        RegimeReason.VOLATILITY_ABOVE_THRESHOLD,
        RegimeReason.VOLATILITY_EXPANDING,
    )
    expansion = classify(feats(atr_fraction=D("0.02")))
    assert expansion.reasons == (RegimeReason.VOLATILITY_EXPANDING,)


def test_conflicting_evidence_is_unknown_not_a_trend_or_range() -> None:
    result = classify(feats(close=D(104)))
    assert result.regime is Regime.UNKNOWN
    assert result.reasons[0] is RegimeReason.CONFLICTING_EVIDENCE


def test_indeterminate_adx_is_unknown() -> None:
    result = classify(feats(adx=D(22)))
    assert result.regime is Regime.UNKNOWN
    assert result.reasons == (
        RegimeReason.TREND_STRENGTH_INDETERMINATE,
        RegimeReason.VOLATILITY_WITHIN_LIMITS,
    )


def test_range_is_not_the_fallback_for_every_non_trending_market() -> None:
    # Weak ADX alone is not enough: a drifting slow EMA or wide EMA spread is not a range.
    drifting = classify(range_feats(slow_slope=D("0.001")))
    assert drifting.regime is Regime.UNKNOWN
    assert drifting.reasons[:2] == (
        RegimeReason.TREND_STRENGTH_WEAK,
        RegimeReason.NO_REGIME_RULE_MATCHED,
    )
    wide = classify(range_feats(ema_fast=D(104)))
    assert wide.regime is Regime.UNKNOWN
    assert RegimeReason.NO_REGIME_RULE_MATCHED in wide.reasons


def test_weak_adx_never_produces_a_trend_even_with_aligned_emas() -> None:
    assert classify(feats(adx=D(10))).regime is not Regime.UPTREND


# --------------------------------------------------------------------------- precedence


VALID_ORDERS = [
    order
    for order in permutations(RuleGroup)
    if order.index(RuleGroup.TREND) < order.index(RuleGroup.RANGE)
]
_WINNING_REGIME = {
    RuleGroup.HIGH_VOLATILITY: Regime.HIGH_VOLATILITY,
    RuleGroup.EXPANSION: Regime.EXPANSION,
}


def test_there_are_twelve_valid_precedence_orders() -> None:
    assert len(VALID_ORDERS) == 12


@pytest.mark.parametrize("order", VALID_ORDERS, ids=lambda o: ">".join(g.value[:3] for g in o))
def test_first_matching_group_in_precedence_wins_over_a_strong_trend(
    order: tuple[RuleGroup, ...],
) -> None:
    # Matches HIGH_VOLATILITY, EXPANSION and TREND simultaneously.
    features = feats(atr_fraction=D("0.05"))
    config = RegimeConfig(precedence=order)
    assert assess_volatility(features, config).high
    assert assess_volatility(features, config).expanding
    assert assess_trend(features, config).evidence is TrendEvidence.UP
    first = next(group for group in order if group is not RuleGroup.RANGE)
    expected = _WINNING_REGIME.get(first, Regime.UPTREND)
    assert classify(features, config).regime is expected


@pytest.mark.parametrize("order", VALID_ORDERS, ids=lambda o: ">".join(g.value[:3] for g in o))
def test_precedence_over_range_when_volatility_also_matches(order: tuple[RuleGroup, ...]) -> None:
    # Weak ADX, tight EMAs, but ATR is high and expanding: RANGE and both volatility rules match.
    features = range_feats(atr_fraction=D("0.05"))
    config = RegimeConfig(precedence=order)
    first = next(group for group in order if group is not RuleGroup.TREND)
    expected = _WINNING_REGIME.get(first, Regime.RANGE)
    assert classify(features, config).regime is expected


def test_default_precedence_high_volatility_overrides_direction_and_expansion() -> None:
    result = classify(feats(atr_fraction=D("0.05")))
    assert result.regime is Regime.HIGH_VOLATILITY


def test_trend_first_precedence_keeps_volatility_context_in_reasons() -> None:
    order = (RuleGroup.TREND, RuleGroup.RANGE, RuleGroup.HIGH_VOLATILITY, RuleGroup.EXPANSION)
    result = classify(feats(atr_fraction=D("0.05")), RegimeConfig(precedence=order))
    assert result.regime is Regime.UPTREND
    assert RegimeReason.VOLATILITY_ABOVE_THRESHOLD in result.reasons
    assert RegimeReason.VOLATILITY_WITHIN_LIMITS not in result.reasons


def test_conflicting_trend_does_not_block_a_later_volatility_group() -> None:
    order = (RuleGroup.TREND, RuleGroup.RANGE, RuleGroup.HIGH_VOLATILITY, RuleGroup.EXPANSION)
    config = RegimeConfig(precedence=order)
    result = classify(feats(close=D(104), atr_fraction=D("0.05")), config)
    # TREND is conflicting and RANGE fails, so the later HIGH_VOLATILITY group still wins.
    assert result.regime is Regime.HIGH_VOLATILITY
