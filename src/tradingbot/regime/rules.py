"""Pure, deterministic regime rules. No I/O, no indicator calculation, no snapshot access.

Each `assess_*` function evaluates one evidence dimension independently of precedence;
`resolve_regime` then applies the configured precedence. UNKNOWN is the final fail-safe.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import assert_never

from tradingbot.domain import Regime
from tradingbot.regime.config import RegimeConfig, RuleGroup
from tradingbot.regime.features import RegimeFeatures
from tradingbot.regime.models import RegimeReason, TrendEvidence, VolatilityEvidence

_ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class VolatilityAssessment:
    """Both volatility conditions, evaluated independently of precedence."""

    high: bool
    expanding: bool

    @property
    def evidence(self) -> VolatilityEvidence:
        if self.high:
            return VolatilityEvidence.HIGH
        if self.expanding:
            return VolatilityEvidence.EXPANDING
        return VolatilityEvidence.NORMAL


@dataclass(frozen=True, slots=True)
class TrendAssessment:
    """Directional evidence plus the ADX strength band it was derived from."""

    evidence: TrendEvidence
    strength_sufficient: bool
    strength_weak: bool


@dataclass(frozen=True, slots=True)
class Resolution:
    """Final regime with ordered reasons (primary reason first)."""

    regime: Regime
    reasons: tuple[RegimeReason, ...]


def assess_volatility(features: RegimeFeatures, config: RegimeConfig) -> VolatilityAssessment:
    """HIGH: `atr_fraction >= high_volatility_atr_fraction`.

    EXPANDING: `atr_fraction >= expansion_ratio * atr_baseline` with `atr_fraction > 0`
    (expressed without division, so a zero baseline is defined: any positive volatility
    appearing from a perfectly flat baseline counts as expansion; zero stays NORMAL).
    """
    high = features.atr_fraction >= config.high_volatility_atr_fraction
    expanding = (
        features.atr_fraction > _ZERO
        and features.atr_fraction >= config.expansion_ratio * features.atr_baseline
    )
    return VolatilityAssessment(high=high, expanding=expanding)


def assess_trend(features: RegimeFeatures, config: RegimeConfig) -> TrendAssessment:
    """Directional evidence.

    With `adx >= trend_adx_threshold`, direction is UP only if ALL hold:
    `ema_fast > ema_mid > ema_slow`, `slow_slope >= +min_trend_slope`, `plus_di > minus_di`,
    `close > ema_mid`; DOWN only if all mirrored conditions hold; otherwise CONFLICTING.
    Below the threshold the evidence is NONE (no trend), whatever the other indicators say.
    """
    sufficient = features.adx >= config.trend_adx_threshold
    weak = features.adx <= config.range_adx_max
    if not sufficient:
        return TrendAssessment(TrendEvidence.NONE, strength_sufficient=False, strength_weak=weak)
    up = (
        features.ema_fast > features.ema_mid > features.ema_slow
        and features.slow_slope >= config.min_trend_slope
        and features.plus_di > features.minus_di
        and features.close > features.ema_mid
    )
    down = (
        features.ema_fast < features.ema_mid < features.ema_slow
        and features.slow_slope <= -config.min_trend_slope
        and features.plus_di < features.minus_di
        and features.close < features.ema_mid
    )
    if up:
        evidence = TrendEvidence.UP
    elif down:
        evidence = TrendEvidence.DOWN
    else:
        evidence = TrendEvidence.CONFLICTING
    return TrendAssessment(evidence, strength_sufficient=True, strength_weak=False)


def range_conditions_met(
    features: RegimeFeatures, trend: TrendAssessment, config: RegimeConfig
) -> bool:
    """RANGE: `adx <= range_adx_max`, `|slow_slope| <= flat_slope_max` and
    `|ema_fast - ema_slow| / close <= max_ema_spread` (all inclusive).
    """
    if not trend.strength_weak:
        return False
    spread = abs(features.ema_fast - features.ema_slow)
    return (
        abs(features.slow_slope) <= config.flat_slope_max
        and spread <= config.max_ema_spread * features.close
    )


def _volatility_reasons(volatility: VolatilityAssessment) -> tuple[RegimeReason, ...]:
    reasons: list[RegimeReason] = []
    if volatility.high:
        reasons.append(RegimeReason.VOLATILITY_ABOVE_THRESHOLD)
    if volatility.expanding:
        reasons.append(RegimeReason.VOLATILITY_EXPANDING)
    if not reasons:
        reasons.append(RegimeReason.VOLATILITY_WITHIN_LIMITS)
    return tuple(reasons)


def _merge(
    primary: tuple[RegimeReason, ...], volatility: VolatilityAssessment
) -> tuple[RegimeReason, ...]:
    merged = list(primary)
    merged.extend(r for r in _volatility_reasons(volatility) if r not in merged)
    return tuple(merged)


def _group_result(
    group: RuleGroup,
    features: RegimeFeatures,
    volatility: VolatilityAssessment,
    trend: TrendAssessment,
    config: RegimeConfig,
) -> Resolution | None:
    match group:
        case RuleGroup.HIGH_VOLATILITY:
            if volatility.high:
                return Resolution(Regime.HIGH_VOLATILITY, _merge((), volatility))
            return None
        case RuleGroup.EXPANSION:
            if volatility.expanding:
                return Resolution(Regime.EXPANSION, _merge((), volatility))
            return None
        case RuleGroup.TREND:
            if trend.evidence not in (TrendEvidence.UP, TrendEvidence.DOWN):
                return None
            regime = Regime.UPTREND if trend.evidence is TrendEvidence.UP else Regime.DOWNTREND
            primary = (
                RegimeReason.TREND_ALIGNMENT_CONFIRMED,
                RegimeReason.TREND_STRENGTH_SUFFICIENT,
            )
            return Resolution(regime, _merge(primary, volatility))
        case RuleGroup.RANGE:
            if not range_conditions_met(features, trend, config):
                return None
            primary = (RegimeReason.RANGE_CONDITIONS_MET, RegimeReason.TREND_STRENGTH_WEAK)
            return Resolution(Regime.RANGE, _merge(primary, volatility))
        case _ as unreachable:
            assert_never(unreachable)


def _unknown_resolution(trend: TrendAssessment, volatility: VolatilityAssessment) -> Resolution:
    if trend.evidence is TrendEvidence.CONFLICTING:
        primary: tuple[RegimeReason, ...] = (
            RegimeReason.CONFLICTING_EVIDENCE,
            RegimeReason.TREND_STRENGTH_SUFFICIENT,
        )
    elif trend.strength_weak:
        primary = (RegimeReason.TREND_STRENGTH_WEAK, RegimeReason.NO_REGIME_RULE_MATCHED)
    else:
        primary = (RegimeReason.TREND_STRENGTH_INDETERMINATE,)
    return Resolution(Regime.UNKNOWN, _merge(primary, volatility))


def resolve_regime(
    features: RegimeFeatures,
    volatility: VolatilityAssessment,
    trend: TrendAssessment,
    config: RegimeConfig,
) -> Resolution:
    """Try rule groups in `config.precedence`; the first match wins, else UNKNOWN."""
    for group in config.precedence:
        result = _group_result(group, features, volatility, trend, config)
        if result is not None:
            return result
    return _unknown_resolution(trend, volatility)
