"""Market Regime Detector: the single public classification entry point."""

from decimal import Decimal

from tradingbot.domain import (
    Candle,
    IncompleteCandleError,
    MarketSnapshot,
    Regime,
    StaleMarketDataError,
)
from tradingbot.indicators import (
    AdxSpec,
    AtrSpec,
    EmaSpec,
    IndicatorSpec,
    InvalidIndicatorInputError,
    calculate_indicators_for_snapshot,
)
from tradingbot.regime.config import RegimeConfig
from tradingbot.regime.features import (
    RegimeFeatures,
    build_features,
    collect_feature_values,
    missing_features,
)
from tradingbot.regime.models import (
    DataQualityContext,
    RegimeClassification,
    RegimeReason,
    TrendEvidence,
    VolatilityEvidence,
)
from tradingbot.regime.rules import assess_trend, assess_volatility, resolve_regime

_MAX_DETAIL_CHARS = 500


def _data_quality(
    snapshot: MarketSnapshot, *, decision_ready: bool, detail: str | None = None
) -> DataQualityContext:
    return DataQualityContext(
        decision_ready=decision_ready,
        status=snapshot.quality,
        is_stale=snapshot.freshness.is_stale,
        age_seconds=snapshot.freshness.age_seconds,
        latest_bar_time=snapshot.freshness.latest_bar_time,
        candle_count=len(snapshot.candles),
        detail=None if detail is None else detail[:_MAX_DETAIL_CHARS],
    )


def _build(
    snapshot: MarketSnapshot,
    config: RegimeConfig,
    *,
    regime: Regime,
    reasons: tuple[RegimeReason, ...],
    trend: TrendEvidence,
    volatility: VolatilityEvidence,
    data_quality: DataQualityContext,
    indicators: dict[str, Decimal] | None = None,
    unavailable: tuple[str, ...] = (),
) -> RegimeClassification:
    candles: tuple[Candle, ...] = snapshot.candles
    return RegimeClassification(
        symbol=snapshot.symbol,
        timeframe=snapshot.timeframe,
        as_of=snapshot.timestamp,
        regime=regime,
        reasons=reasons,
        trend_evidence=trend,
        volatility_evidence=volatility,
        indicators=indicators or {},
        unavailable_features=unavailable,
        thresholds=config,
        config_fingerprint=config.fingerprint(),
        data_quality=data_quality,
        first_candle_open_time=candles[0].open_time if candles else None,
        latest_candle_open_time=candles[-1].open_time if candles else None,
        latest_candle_close_time=candles[-1].close_time if candles else None,
    )


def _unknown(
    snapshot: MarketSnapshot,
    config: RegimeConfig,
    reason: RegimeReason,
    data_quality: DataQualityContext,
    *,
    indicators: dict[str, Decimal] | None = None,
    unavailable: tuple[str, ...] = (),
) -> RegimeClassification:
    return _build(
        snapshot,
        config,
        regime=Regime.UNKNOWN,
        reasons=(reason,),
        trend=TrendEvidence.UNAVAILABLE,
        volatility=VolatilityEvidence.UNAVAILABLE,
        data_quality=data_quality,
        indicators=indicators,
        unavailable=unavailable,
    )


def _indicator_specs(config: RegimeConfig) -> list[IndicatorSpec]:
    return [
        EmaSpec(period=config.ema_fast_period),
        EmaSpec(period=config.ema_mid_period),
        EmaSpec(period=config.ema_slow_period),
        AdxSpec(period=config.adx_period),
        AtrSpec(period=config.atr_period),
    ]


def classify_regime(
    snapshot: MarketSnapshot, config: RegimeConfig | None = None
) -> RegimeClassification:
    """Classify the market regime at the snapshot's latest closed candle.

    Fail-safe behavior (never raises for data problems; never returns a normal regime):
      1. snapshot not decision-ready, or candles rejected by the Stage 3 validator
         (gap, look-ahead, ordering, incomplete) -> UNKNOWN / `DATA_QUALITY_REJECTED`;
      2. fewer candles than `min_history_candles` -> UNKNOWN / `INSUFFICIENT_HISTORY`;
      3. any required feature unavailable -> UNKNOWN / `INDICATOR_UNAVAILABLE`;
      4. otherwise the configured rule precedence decides, with UNKNOWN as the fallback.

    The snapshot is never modified, and the result contains no signal or trade decision.
    """
    cfg = config if config is not None else RegimeConfig()

    try:
        snapshot.require_decision_ready()
    except (IncompleteCandleError, StaleMarketDataError) as exc:
        detail = f"{type(exc).__name__}: {exc}"
        return _unknown(
            snapshot,
            cfg,
            RegimeReason.DATA_QUALITY_REJECTED,
            _data_quality(snapshot, decision_ready=False, detail=detail),
        )

    if len(snapshot.candles) < cfg.min_history_candles:
        detail = f"{len(snapshot.candles)} candles supplied, {cfg.min_history_candles} required."
        return _unknown(
            snapshot,
            cfg,
            RegimeReason.INSUFFICIENT_HISTORY,
            _data_quality(snapshot, decision_ready=True, detail=detail),
        )

    try:
        ema_fast, ema_mid, ema_slow, adx, atr = calculate_indicators_for_snapshot(
            snapshot, _indicator_specs(cfg)
        )
    except InvalidIndicatorInputError as exc:
        detail = f"{type(exc).__name__}: {exc}"
        return _unknown(
            snapshot,
            cfg,
            RegimeReason.DATA_QUALITY_REJECTED,
            _data_quality(snapshot, decision_ready=False, detail=detail),
        )

    values = collect_feature_values(snapshot.candles, ema_fast, ema_mid, ema_slow, adx, atr, cfg)
    quality = _data_quality(snapshot, decision_ready=True)
    features: RegimeFeatures | None = build_features(values)
    if features is None:
        return _unknown(
            snapshot,
            cfg,
            RegimeReason.INDICATOR_UNAVAILABLE,
            quality,
            indicators=values,
            unavailable=missing_features(values),
        )

    volatility = assess_volatility(features, cfg)
    trend = assess_trend(features, cfg)
    resolution = resolve_regime(features, volatility, trend, cfg)
    return _build(
        snapshot,
        cfg,
        regime=resolution.regime,
        reasons=resolution.reasons,
        trend=trend.evidence,
        volatility=volatility.evidence,
        data_quality=quality,
        indicators=values,
    )
