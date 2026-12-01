"""Stage 3 indicator engine input-validation, gating and integration tests."""

from contextlib import AbstractContextManager
from datetime import timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.data import HistoricalCandleStore
from tradingbot.domain import (
    Candle,
    IncompleteCandleError,
    StaleMarketDataError,
    Timeframe,
)
from tradingbot.indicators import (
    AdxSpec,
    AtrSpec,
    BollingerSpec,
    EmaSpec,
    IndicatorError,
    IndicatorSpec,
    InvalidIndicatorInputError,
    RsiSpec,
    SmaSpec,
    calculate_indicator,
    calculate_indicators,
    calculate_indicators_for_snapshot,
    validate_candle_sequence,
)
from unit.data_support import BASE_OPEN, NAIVE_TIME, STEP
from unit.indicator_reference import candles_from_closes, candles_from_ohlc, lcg_ohlc, shifted

SPEC = SmaSpec(period=3)


@pytest.fixture
def candles() -> list[Candle]:
    return candles_from_ohlc(lcg_ohlc(12))


def _raises(match: str) -> AbstractContextManager[Any]:
    return pytest.raises(InvalidIndicatorInputError, match=match)


# --------------------------------------------------------------------------- validation


def test_valid_sequence_passes_validation(candles: list[Candle]) -> None:
    validate_candle_sequence(candles)
    validate_candle_sequence(candles, as_of=candles[-1].close_time)


def test_errors_share_a_common_base_and_are_value_errors() -> None:
    assert issubclass(InvalidIndicatorInputError, IndicatorError)
    assert issubclass(InvalidIndicatorInputError, ValueError)


def test_empty_candles_are_rejected() -> None:
    with _raises("At least one candle"):
        calculate_indicator([], SPEC)


def test_empty_specs_are_rejected(candles: list[Candle]) -> None:
    with _raises("At least one indicator spec"):
        calculate_indicators(candles, [])


def test_duplicate_timestamp_is_rejected(candles: list[Candle]) -> None:
    candles.insert(5, candles[4])
    with _raises("duplicates the previous timestamp"):
        calculate_indicator(candles, SPEC)


def test_out_of_order_candles_are_rejected_not_sorted(candles: list[Candle]) -> None:
    candles[4], candles[5] = candles[5], candles[4]
    with _raises("strictly ascending"):
        calculate_indicator(candles, SPEC)


def test_reversed_candles_are_rejected(candles: list[Candle]) -> None:
    with _raises("strictly ascending"):
        calculate_indicator(list(reversed(candles)), SPEC)


def test_missing_candle_gap_is_rejected_and_counted(candles: list[Candle]) -> None:
    del candles[6]
    with _raises(r"1 missing interval\(s\)"):
        calculate_indicator(candles, SPEC)


def test_multi_interval_gap_reports_missing_count(candles: list[Candle]) -> None:
    del candles[5:8]
    with _raises(r"3 missing interval\(s\)"):
        calculate_indicator(candles, SPEC)


def test_misaligned_candle_is_rejected(candles: list[Candle]) -> None:
    candles[5:] = [shifted(candle, 2) for candle in candles[5:]]
    with _raises("not aligned"):
        calculate_indicator(candles, SPEC)


def test_overlapping_candle_is_rejected(candles: list[Candle]) -> None:
    candles[5] = shifted(candles[5], -3)
    with _raises("not aligned"):
        calculate_indicator(candles, SPEC)


@pytest.mark.parametrize("position", [0, 5, -1])
def test_incomplete_candle_anywhere_is_rejected(candles: list[Candle], position: int) -> None:
    candles[position] = candles[position].model_copy(update={"is_closed": False})
    with _raises("incomplete"):
        calculate_indicator(candles, SPEC)


def test_mixed_symbol_is_rejected(candles: list[Candle]) -> None:
    candles[3] = candles[3].model_copy(update={"symbol": "ETH/USDT"})
    with _raises("mixed series"):
        calculate_indicator(candles, SPEC)


def test_mixed_timeframe_is_rejected(candles: list[Candle]) -> None:
    other = candles_from_closes(["100"] * 12, timeframe=Timeframe.M15)
    candles[3] = other[3]
    with _raises("mixed series"):
        calculate_indicator(candles, SPEC)


def test_naive_as_of_is_rejected(candles: list[Candle]) -> None:
    with _raises("timezone-aware"):
        calculate_indicator(candles, SPEC, as_of=NAIVE_TIME)


def test_as_of_before_last_close_is_look_ahead(candles: list[Candle]) -> None:
    with _raises("look-ahead"):
        calculate_indicator(candles, SPEC, as_of=candles[-1].close_time - timedelta(seconds=1))


def test_as_of_equal_to_last_close_is_allowed(candles: list[Candle]) -> None:
    series = calculate_indicator(candles, SPEC, as_of=candles[-1].close_time)
    assert series.latest_as_of == candles[-1].close_time


def test_as_of_after_last_close_is_allowed(candles: list[Candle]) -> None:
    series = calculate_indicator(candles, SPEC, as_of=candles[-1].close_time + 10 * STEP)
    assert len(series.points) == len(candles)


def test_non_utc_aware_as_of_is_normalised(candles: list[Candle]) -> None:
    from_offset = candles[-1].close_time.astimezone(timezone(timedelta(hours=5)))
    series = calculate_indicator(candles, SPEC, as_of=from_offset)
    assert len(series.points) == len(candles)


def test_invalid_input_never_returns_partial_results(candles: list[Candle]) -> None:
    del candles[6]
    with pytest.raises(InvalidIndicatorInputError):
        calculate_indicators(candles, [SPEC, EmaSpec(period=3)])


# --------------------------------------------------------------------------- multi-indicator


def test_multiple_indicators_are_returned_in_spec_order(candles: list[Candle]) -> None:
    specs: list[IndicatorSpec] = [
        BollingerSpec(period=4, multiplier=Decimal(2)),
        RsiSpec(period=3),
        AdxSpec(period=2),
        AtrSpec(period=3),
        EmaSpec(period=3),
        SmaSpec(period=3),
    ]
    results = calculate_indicators(candles, specs)
    assert [series.spec for series in results] == specs
    for series in results:
        assert len(series.points) == len(candles)
    assert results[0] == calculate_indicator(candles, specs[0])


def test_fewer_candles_than_required_yields_only_warmup_not_an_error() -> None:
    series = calculate_indicator(candles_from_closes(["10", "11"]), SmaSpec(period=50))
    assert not any(point.is_ready for point in series.points)
    assert series.warmup_candles == 49


# --------------------------------------------------------------------------- output bounds


def test_output_exceeding_decimal_bounds_fails_closed() -> None:
    """A band above the domain Decimal limit raises rather than returning a bad value."""
    huge = "999999999999999999"
    candles = candles_from_closes(["1", huge])
    with pytest.raises(ValidationError):
        calculate_indicator(candles, BollingerSpec(period=2, multiplier=Decimal(10)))


def test_large_but_in_bounds_prices_are_exact() -> None:
    price = "123456789012345678.123456789012345678"
    series = calculate_indicator(candles_from_closes([price] * 3), SmaSpec(period=3))
    assert series.latest.values["value"] == Decimal(price)


# --------------------------------------------------------------------------- snapshot gating


def _store(count: int, *, gap_after: int | None = None) -> HistoricalCandleStore:
    store = HistoricalCandleStore()
    rows = candles_from_ohlc(lcg_ohlc(count))
    if gap_after is not None:
        del rows[gap_after]
    store.save_candles(rows)
    return store


def _specs() -> list[IndicatorSpec]:
    return [SmaSpec(period=5), AdxSpec(period=3)]


def test_snapshot_integration_produces_results_aligned_to_snapshot() -> None:
    store = _store(30)
    as_of = BASE_OPEN + 30 * STEP
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 20)
    results = calculate_indicators_for_snapshot(snapshot, _specs())
    assert len(results) == 2
    for series in results:
        assert len(series.points) == 20
        assert series.latest_as_of == snapshot.freshness.latest_bar_time
        assert series.latest.is_ready
    assert results[0] == calculate_indicator(snapshot.candles, SmaSpec(period=5))


def test_snapshot_does_not_leak_candles_after_as_of() -> None:
    store = _store(30)
    early = store.create_snapshot("BTC/USDT", Timeframe.M5, BASE_OPEN + 15 * STEP, 10)
    series = calculate_indicators_for_snapshot(early, [SmaSpec(period=3)])[0]
    assert series.latest_as_of <= early.timestamp
    assert series.latest.open_time == BASE_OPEN + 14 * STEP


def test_snapshot_with_incomplete_tail_is_refused() -> None:
    store = HistoricalCandleStore()
    rows = candles_from_ohlc(lcg_ohlc(12))
    rows[-1] = rows[-1].model_copy(update={"is_closed": False})
    store.save_candles(rows)
    snapshot = store.create_snapshot(
        "BTC/USDT",
        Timeframe.M5,
        BASE_OPEN + 11 * STEP + timedelta(minutes=1),
        10,
        include_incomplete_tail=True,
    )
    with pytest.raises(IncompleteCandleError):
        calculate_indicators_for_snapshot(snapshot, _specs())


def test_stale_snapshot_is_refused() -> None:
    store = _store(12)
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, BASE_OPEN + 40 * STEP, 10)
    with pytest.raises(StaleMarketDataError):
        calculate_indicators_for_snapshot(snapshot, _specs())


def test_degraded_short_snapshot_is_refused() -> None:
    store = _store(5)
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, BASE_OPEN + 5 * STEP, 10)
    with pytest.raises(StaleMarketDataError):
        calculate_indicators_for_snapshot(snapshot, _specs())


def test_gapped_snapshot_is_refused() -> None:
    store = _store(30, gap_after=20)
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, BASE_OPEN + 29 * STEP, 20)
    with pytest.raises(StaleMarketDataError):
        calculate_indicators_for_snapshot(snapshot, _specs())
