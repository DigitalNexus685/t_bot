"""Stage 4 detector tests: scenarios, data-quality gating, determinism and integration."""

from datetime import timedelta
from decimal import Context, Decimal, localcontext
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.data import HistoricalCandleStore
from tradingbot.domain import (
    Candle,
    DataFreshness,
    DataQualityStatus,
    MarketSnapshot,
    Regime,
    Timeframe,
)
from tradingbot.regime import (
    RegimeClassification,
    RegimeConfig,
    RegimeReason,
    RuleGroup,
    TrendEvidence,
    VolatilityEvidence,
    classify_regime,
)
from tradingbot.regime.features import collect_feature_values
from unit import regime_support as rs
from unit.data_support import BASE_OPEN, STEP


def classify_rows(rows: list[rs.Row], config: RegimeConfig | None = None) -> RegimeClassification:
    return classify_regime(rs.snapshot_from_rows(rows), config)


# --------------------------------------------------------------------------- scenarios


def test_steady_rise_is_an_uptrend() -> None:
    result = classify_rows(rs.uptrend_rows())
    assert result.regime is Regime.UPTREND
    assert result.trend_evidence is TrendEvidence.UP
    assert result.volatility_evidence is VolatilityEvidence.NORMAL
    assert result.reasons == (
        RegimeReason.TREND_ALIGNMENT_CONFIRMED,
        RegimeReason.TREND_STRENGTH_SUFFICIENT,
        RegimeReason.VOLATILITY_WITHIN_LIMITS,
    )
    assert result.is_classified


def test_steady_fall_is_a_downtrend() -> None:
    result = classify_rows(rs.downtrend_rows())
    assert result.regime is Regime.DOWNTREND
    assert result.trend_evidence is TrendEvidence.DOWN
    assert result.indicators["plus_di"] < result.indicators["minus_di"]


def test_triangle_wave_is_a_range() -> None:
    result = classify_rows(rs.range_rows())
    assert result.regime is Regime.RANGE
    assert result.trend_evidence is TrendEvidence.NONE
    assert result.reasons[:2] == (
        RegimeReason.RANGE_CONDITIONS_MET,
        RegimeReason.TREND_STRENGTH_WEAK,
    )


def test_calm_then_widening_ranges_is_an_expansion() -> None:
    result = classify_rows(rs.expansion_rows())
    assert result.regime is Regime.EXPANSION
    assert result.volatility_evidence is VolatilityEvidence.EXPANDING
    assert result.reasons == (RegimeReason.VOLATILITY_EXPANDING,)
    assert result.indicators["atr_fraction"] < RegimeConfig().high_volatility_atr_fraction
    assert result.indicators["atr_ratio"] >= RegimeConfig().expansion_ratio


def test_very_wide_ranges_are_high_volatility() -> None:
    result = classify_rows(rs.high_volatility_rows())
    assert result.regime is Regime.HIGH_VOLATILITY
    assert result.volatility_evidence is VolatilityEvidence.HIGH
    assert result.reasons == (RegimeReason.VOLATILITY_ABOVE_THRESHOLD,)
    assert result.indicators["atr_fraction"] >= RegimeConfig().high_volatility_atr_fraction


def test_strong_adx_with_conflicting_direction_is_unknown() -> None:
    result = classify_rows(rs.reversal_rows())
    assert result.regime is Regime.UNKNOWN
    assert result.trend_evidence is TrendEvidence.CONFLICTING
    assert result.reasons[0] is RegimeReason.CONFLICTING_EVIDENCE
    assert result.indicators["adx"] >= RegimeConfig().trend_adx_threshold


def test_directional_context_survives_a_volatility_override() -> None:
    result = classify_rows(rs.high_and_expanding_rows())
    assert result.regime is Regime.HIGH_VOLATILITY
    assert result.trend_evidence is TrendEvidence.CONFLICTING
    assert result.reasons == (
        RegimeReason.VOLATILITY_ABOVE_THRESHOLD,
        RegimeReason.VOLATILITY_EXPANDING,
    )


def test_perfectly_flat_market_is_a_range_with_zero_baseline() -> None:
    result = classify_rows(rs.flat_rows(500))
    assert result.regime is Regime.RANGE
    assert result.indicators["atr_baseline"] == 0
    assert "atr_ratio" not in result.indicators  # undefined, so absent rather than defaulted


def test_first_movement_after_a_flat_baseline_is_an_expansion() -> None:
    result = classify_rows([*rs.flat_rows(499), ("100", "101", "99.5", "100")])
    assert result.regime is Regime.EXPANSION
    assert result.indicators["atr_baseline"] == 0
    assert "atr_ratio" not in result.indicators


# ------------------------------------------------------------------ precedence in scenarios


def test_default_precedence_prefers_high_volatility_over_expansion() -> None:
    assert classify_rows(rs.high_and_expanding_rows()).regime is Regime.HIGH_VOLATILITY


def test_configured_precedence_can_prefer_expansion() -> None:
    order = (RuleGroup.EXPANSION, RuleGroup.HIGH_VOLATILITY, RuleGroup.TREND, RuleGroup.RANGE)
    result = classify_rows(rs.high_and_expanding_rows(), RegimeConfig(precedence=order))
    assert result.regime is Regime.EXPANSION
    assert result.volatility_evidence is VolatilityEvidence.HIGH
    assert RegimeReason.VOLATILITY_ABOVE_THRESHOLD in result.reasons


def test_thresholds_in_the_config_change_the_outcome() -> None:
    rows = rs.uptrend_rows()
    assert classify_rows(rows).regime is Regime.UPTREND
    strict = RegimeConfig(min_trend_slope="0.5")
    assert classify_rows(rows, strict).regime is Regime.UNKNOWN
    permissive = RegimeConfig(high_volatility_atr_fraction="0.004")
    assert classify_rows(rows, permissive).regime is Regime.HIGH_VOLATILITY


def test_result_records_the_thresholds_and_fingerprint_used() -> None:
    config = RegimeConfig(trend_adx_threshold="30")
    result = classify_rows(rs.uptrend_rows(), config)
    assert result.thresholds == config
    assert result.config_fingerprint == config.fingerprint()
    assert result.config_fingerprint != RegimeConfig().fingerprint()


def test_default_config_is_used_when_none_is_supplied() -> None:
    result = classify_rows(rs.uptrend_rows())
    assert result.thresholds == RegimeConfig()


# --------------------------------------------------------------------------- history


def test_exactly_the_minimum_history_is_classified() -> None:
    config = RegimeConfig(min_history_candles=220)
    result = classify_rows(rs.uptrend_rows(220), config)
    assert result.regime is Regime.UPTREND
    assert result.unavailable_features == ()


def test_one_candle_short_of_the_minimum_is_unknown_insufficient_history() -> None:
    config = RegimeConfig(min_history_candles=220)
    result = classify_rows(rs.uptrend_rows(219), config)
    assert result.regime is Regime.UNKNOWN
    assert result.reasons == (RegimeReason.INSUFFICIENT_HISTORY,)
    assert result.data_quality.decision_ready
    assert result.data_quality.candle_count == 219
    assert result.indicators == {}
    assert result.trend_evidence is TrendEvidence.UNAVAILABLE
    assert result.volatility_evidence is VolatilityEvidence.UNAVAILABLE


def test_default_history_requirement_is_enforced() -> None:
    result = classify_rows(rs.uptrend_rows(399))
    assert result.reasons == (RegimeReason.INSUFFICIENT_HISTORY,)
    assert classify_rows(rs.uptrend_rows(400)).regime is Regime.UPTREND


def test_missing_indicators_yield_unknown_never_a_default_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = collect_feature_values

    def without_adx(*args: Any, **kwargs: Any) -> dict[str, Decimal]:
        values = original(*args, **kwargs)
        for name in ("adx", "plus_di", "minus_di"):
            del values[name]
        return values

    monkeypatch.setattr("tradingbot.regime.detector.collect_feature_values", without_adx)
    result = classify_rows(rs.uptrend_rows())
    assert result.regime is Regime.UNKNOWN
    assert result.reasons == (RegimeReason.INDICATOR_UNAVAILABLE,)
    assert result.unavailable_features == ("adx", "plus_di", "minus_di")
    assert "adx" not in result.indicators
    assert "ema_slow" in result.indicators  # available features are still reported


# --------------------------------------------------------------------------- data quality


def _assert_rejected(result: RegimeClassification, fragment: str) -> None:
    assert result.regime is Regime.UNKNOWN
    assert result.reasons == (RegimeReason.DATA_QUALITY_REJECTED,)
    assert not result.data_quality.decision_ready
    assert result.data_quality.detail is not None
    assert fragment in result.data_quality.detail
    assert result.indicators == {}
    assert result.trend_evidence is TrendEvidence.UNAVAILABLE
    assert result.volatility_evidence is VolatilityEvidence.UNAVAILABLE
    assert not result.is_classified


@pytest.fixture
def candles() -> list[Candle]:
    return rs.candles_for(rs.uptrend_rows())


def test_stale_snapshot_is_rejected(candles: list[Candle]) -> None:
    snapshot = rs.snapshot_for(
        candles, timestamp=candles[-1].close_time + 3 * STEP, max_staleness=STEP
    )
    assert snapshot.freshness.is_stale
    result = classify_regime(snapshot)
    _assert_rejected(result, "stale")
    assert result.data_quality.is_stale


@pytest.mark.parametrize(
    "status",
    [
        DataQualityStatus.DEGRADED,
        DataQualityStatus.STALE,
        DataQualityStatus.GAP_DETECTED,
        DataQualityStatus.INVALID,
    ],
)
def test_non_ok_snapshot_quality_is_rejected(
    candles: list[Candle], status: DataQualityStatus
) -> None:
    result = classify_regime(rs.snapshot_for(candles, quality=status))
    _assert_rejected(result, status.value)
    assert result.data_quality.status is status


def test_incomplete_tail_candle_is_rejected(candles: list[Candle]) -> None:
    candles[-1] = candles[-1].model_copy(update={"is_closed": False})
    result = classify_regime(rs.snapshot_for(candles, quality=DataQualityStatus.INCOMPLETE))
    _assert_rejected(result, "incomplete")


def test_incomplete_candle_in_the_middle_is_rejected_even_if_snapshot_says_ok(
    candles: list[Candle],
) -> None:
    candles[250] = candles[250].model_copy(update={"is_closed": False})
    with pytest.raises(ValidationError, match="Only the final tail candle"):
        rs.snapshot_for(candles)  # the domain model already refuses this snapshot
    result = classify_regime(rs.snapshot_for(candles, validate=False))  # defense in depth
    _assert_rejected(result, "incomplete")


def test_hidden_gap_is_never_filled_even_if_snapshot_claims_ok(candles: list[Candle]) -> None:
    del candles[300]
    result = classify_regime(rs.snapshot_for(candles))
    _assert_rejected(result, "missing interval")


def test_look_ahead_candle_is_rejected() -> None:
    candles = rs.candles_for(rs.uptrend_rows())
    known = candles[-2].close_time
    freshness = DataFreshness(
        as_of=known,
        latest_bar_time=known,
        age_seconds=Decimal(0),
        max_allowed_staleness_seconds=Decimal(300),
        is_stale=False,
    )
    fields: dict[str, Any] = {
        "symbol": candles[0].symbol,
        "timeframe": candles[0].timeframe,
        "timestamp": known,
        "candles": tuple(candles),  # the last candle closes AFTER the snapshot timestamp
        "quality": DataQualityStatus.OK,
        "freshness": freshness,
    }
    with pytest.raises(ValidationError, match="Look-ahead violation"):
        MarketSnapshot(**fields)  # the domain model already refuses this snapshot
    result = classify_regime(MarketSnapshot.model_construct(**fields))  # defense in depth
    _assert_rejected(result, "look-ahead")


def test_snapshot_without_candles_is_rejected() -> None:
    as_of = BASE_OPEN + 10 * STEP
    snapshot = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=as_of,
        candles=(),
        quality=DataQualityStatus.OK,
        freshness=DataFreshness(
            as_of=as_of,
            latest_bar_time=as_of,
            age_seconds=Decimal(0),
            max_allowed_staleness_seconds=Decimal(300),
            is_stale=False,
        ),
    )
    result = classify_regime(snapshot)
    assert result.regime is Regime.UNKNOWN
    assert result.reasons == (RegimeReason.DATA_QUALITY_REJECTED,)
    assert result.first_candle_open_time is None
    assert result.latest_candle_close_time is None


def test_rejected_results_never_carry_a_normal_regime_for_any_good_scenario() -> None:
    for rows in (
        rs.uptrend_rows(),
        rs.downtrend_rows(),
        rs.range_rows(),
        rs.expansion_rows(),
        rs.high_volatility_rows(),
    ):
        stale = rs.snapshot_for(
            rs.candles_for(rows),
            timestamp=BASE_OPEN + (len(rows) + 5) * STEP,
        )
        assert classify_regime(stale).regime is Regime.UNKNOWN


# ------------------------------------------------------------- time, output, determinism


def test_output_times_are_utc_and_describe_the_source_candles() -> None:
    candles = rs.candles_for(rs.uptrend_rows())
    result = classify_regime(rs.snapshot_for(candles))
    assert result.symbol == "BTC/USDT"
    assert result.timeframe is Timeframe.M5
    assert result.as_of == candles[-1].close_time
    assert result.first_candle_open_time == candles[0].open_time
    assert result.latest_candle_open_time == candles[-1].open_time
    assert result.latest_candle_close_time == candles[-1].close_time
    assert result.data_quality.candle_count == len(candles)
    for moment in (
        result.as_of,
        result.first_candle_open_time,
        result.latest_candle_close_time,
        result.data_quality.latest_bar_time,
    ):
        assert moment is not None
        assert moment.utcoffset() == timedelta(0)


def test_classification_is_deterministic() -> None:
    snapshot = rs.snapshot_from_rows(rs.uptrend_rows())
    first = classify_regime(snapshot)
    second = classify_regime(snapshot)
    assert first == second
    assert first.model_dump_json() == second.model_dump_json()


def test_classification_ignores_the_ambient_decimal_context() -> None:
    snapshot = rs.snapshot_from_rows(rs.range_rows())
    baseline = classify_regime(snapshot)
    with localcontext(Context(prec=4)):
        constrained = classify_regime(snapshot)
    assert constrained == baseline


def test_snapshot_is_never_modified() -> None:
    snapshot = rs.snapshot_from_rows(rs.uptrend_rows())
    before = snapshot.model_dump_json()
    classify_regime(snapshot)
    assert snapshot.model_dump_json() == before
    assert snapshot.regime is Regime.UNKNOWN
    assert len(snapshot.features) == 0


def test_result_round_trips_through_json_with_exact_decimals() -> None:
    result = classify_rows(rs.uptrend_rows())
    payload = result.model_dump_json()
    assert RegimeClassification.model_validate_json(payload) == result
    assert '"regime":"UPTREND"' in payload
    assert '"TREND_ALIGNMENT_CONFIRMED"' in payload
    assert f'"config_fingerprint":"{RegimeConfig().fingerprint()}"' in payload


def test_rejected_result_round_trips_through_json(candles: list[Candle]) -> None:
    rejected = classify_regime(rs.snapshot_for(candles, quality=DataQualityStatus.DEGRADED))
    assert RegimeClassification.model_validate_json(rejected.model_dump_json()) == rejected


def test_result_is_immutable() -> None:
    result = classify_rows(rs.uptrend_rows())
    with pytest.raises(ValidationError, match="frozen"):
        result.regime = Regime.RANGE  # type: ignore[misc]
    with pytest.raises(TypeError):
        result.indicators["close"] = Decimal(1)  # type: ignore[index]


def test_indicator_values_are_exact_decimals_at_a_fixed_scale() -> None:
    result = classify_rows(rs.uptrend_rows())
    for name, value in result.indicators.items():
        if name != "close":
            assert value.as_tuple().exponent == -18, name


# --------------------------------------------------------------------------- integration


def test_store_snapshot_integration_and_no_future_leakage() -> None:
    full_rows = rs.uptrend_rows(520)
    full_candles = rs.candles_for(full_rows)
    as_of = full_candles[449].close_time

    long_store = HistoricalCandleStore()
    long_store.save_candles(full_candles)
    with_future = long_store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 450)

    short_store = HistoricalCandleStore()
    short_store.save_candles(full_candles[:450])
    without_future = short_store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 450)

    a = classify_regime(with_future)
    b = classify_regime(without_future)
    assert a.regime is Regime.UPTREND
    assert a == b  # candles after as_of cannot influence the result


def test_store_snapshot_shorter_than_requested_lookback_is_rejected() -> None:
    store = HistoricalCandleStore()
    store.save_candles(rs.candles_for(rs.uptrend_rows(300)))
    as_of = BASE_OPEN + 300 * STEP
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 450)
    assert snapshot.quality is DataQualityStatus.DEGRADED
    assert classify_regime(snapshot).reasons == (RegimeReason.DATA_QUALITY_REJECTED,)


def test_store_snapshot_with_stale_as_of_is_rejected() -> None:
    store = HistoricalCandleStore()
    store.save_candles(rs.candles_for(rs.uptrend_rows(450)))
    as_of = BASE_OPEN + 460 * STEP
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 450)
    assert classify_regime(snapshot).reasons == (RegimeReason.DATA_QUALITY_REJECTED,)
