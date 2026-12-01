"""Unit tests for domain primitives, Timeframe, Regime, Candle, and MarketSnapshot."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.domain import (
    Candle,
    DataFreshness,
    DataQualityStatus,
    DataSourceType,
    IncompleteCandleError,
    MarketSnapshot,
    Regime,
    StaleMarketDataError,
    Timeframe,
    parse_exact_decimal,
    parse_utc_datetime,
)


def _make_candle(
    *,
    symbol: str = "BTC/USDT",
    timeframe: Timeframe = Timeframe.M5,
    open_time: datetime = datetime(2026, 1, 15, 12, 0, tzinfo=UTC),
    close_time: datetime | None = None,
    open_p: str = "42000.00",
    high_p: str = "42150.50",
    low_p: str = "41950.25",
    close_p: str = "42100.00",
    volume: str = "18.75",
    is_closed: bool = True,
) -> Candle:
    resolved_close = open_time + timeframe.duration if close_time is None else close_time
    return Candle(
        symbol=symbol,
        timeframe=timeframe,
        open_time=open_time,
        close_time=resolved_close,
        open=Decimal(open_p),
        high=Decimal(high_p),
        low=Decimal(low_p),
        close=Decimal(close_p),
        volume=Decimal(volume),
        is_closed=is_closed,
        exchange="binance",
        source="historical_parquet",
        source_type=DataSourceType.HISTORICAL_FILE,
    )


def test_regime_and_timeframe_enums_cover_all_spec_variants() -> None:
    assert {r.value for r in Regime} == {
        "UPTREND",
        "DOWNTREND",
        "RANGE",
        "EXPANSION",
        "HIGH_VOLATILITY",
        "UNKNOWN",
    }

    expected_minutes = {
        Timeframe.M1: 1,
        Timeframe.M3: 3,
        Timeframe.M5: 5,
        Timeframe.M15: 15,
        Timeframe.M30: 30,
        Timeframe.H1: 60,
        Timeframe.H2: 120,
        Timeframe.H4: 240,
        Timeframe.H6: 360,
        Timeframe.H12: 720,
        Timeframe.D1: 1440,
        Timeframe.W1: 10080,
    }
    assert set(expected_minutes.keys()) == set(Timeframe)
    for tf, mins in expected_minutes.items():
        assert tf.duration == timedelta(minutes=mins)


def test_utc_datetime_and_decimal_primitive_validation() -> None:
    plus_two = timezone(timedelta(hours=2))
    converted = parse_utc_datetime(datetime(2026, 5, 1, 14, 0, tzinfo=plus_two))
    assert converted == datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    assert converted.tzinfo is UTC

    iso_converted = parse_utc_datetime("2026-05-01T14:00:00+02:00")
    assert iso_converted == datetime(2026, 5, 1, 12, 0, tzinfo=UTC)

    # Naive datetimes and offset-less strings must be rejected
    with pytest.raises(ValueError, match="Naive datetime"):
        parse_utc_datetime(datetime(2026, 5, 1, 12, 0))  # noqa: DTZ001
    with pytest.raises(ValueError, match="lacks timezone offset"):
        parse_utc_datetime("2026-05-01T12:00:00")
    with pytest.raises(ValueError, match="cannot be empty"):
        parse_utc_datetime("   ")
    with pytest.raises(ValueError, match="Invalid ISO-8601"):
        parse_utc_datetime("not-a-timestamp")
    with pytest.raises(ValueError, match="Unsupported datetime"):
        parse_utc_datetime(1700000000)

    # ExactDecimal conversions and rejections
    assert parse_exact_decimal(0.005) == Decimal("0.005")
    assert parse_exact_decimal(42) == Decimal("42")
    assert parse_exact_decimal(" 123.45 ") == Decimal("123.45")
    for invalid_val in (True, float("nan"), Decimal("Infinity"), "", "abc", object()):
        with pytest.raises(ValueError, match=r"Decimal|finite|empty|Boolean|Unsupported"):
            parse_exact_decimal(invalid_val)


def test_valid_candle_serialization_immutability_and_utc_normalization() -> None:
    tz_minus_five = timezone(timedelta(hours=-5))
    candle = Candle(
        symbol=" btc/usdt ",
        timeframe=Timeframe.H1,
        open_time=datetime(2026, 2, 1, 7, 0, tzinfo=tz_minus_five),
        close_time=datetime(2026, 2, 1, 8, 0, tzinfo=tz_minus_five),
        open=Decimal("50000"),
        high=Decimal("50500"),
        low=Decimal("49800"),
        close=Decimal("50200"),
        volume=Decimal("0"),
        is_closed=True,
        exchange=" BINANCE ",
        source=" REST_API ",
    )

    assert candle.symbol == "BTC/USDT"
    assert candle.exchange == "binance"
    assert candle.source == "rest_api"
    assert candle.open_time == datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
    assert candle.close_time == datetime(2026, 2, 1, 13, 0, tzinfo=UTC)
    assert candle.require_closed() is candle

    json_str = candle.model_dump_json()
    restored = Candle.model_validate_json(json_str)
    assert restored == candle

    with pytest.raises(ValidationError):
        candle.close = Decimal("51000")  # type: ignore[misc]


@pytest.mark.parametrize(
    ("overrides", "error_pattern"),
    [
        ({"high_p": "41900.00", "low_p": "41950.25"}, "high .* cannot be below low"),
        ({"high_p": "42050.00", "close_p": "42100.00"}, "high .* must be >= open"),
        ({"low_p": "42050.00", "open_p": "42000.00"}, "low .* must be <= open"),
        ({"open_p": "0"}, "strictly positive"),
        ({"volume": "-1.5"}, "non-negative"),
        (
            {"close_time": datetime(2026, 1, 15, 12, 0, tzinfo=UTC)},
            "strictly after open_time",
        ),
        (
            {"close_time": datetime(2026, 1, 15, 12, 4, 59, tzinfo=UTC)},
            "does not match timeframe '5m' duration",
        ),
        ({"symbol": "INVALID SYMBOL!"}, "Invalid market symbol"),
    ],
)
def test_candle_rejects_invalid_ohlcv_and_timestamp_intervals(
    overrides: dict[str, Any],
    error_pattern: str,
) -> None:
    with pytest.raises(ValidationError, match=error_pattern):
        _make_candle(**overrides)


def test_incomplete_candle_cannot_pass_closed_bar_guard() -> None:
    forming = _make_candle(is_closed=False)
    assert forming.is_closed is False
    with pytest.raises(IncompleteCandleError, match="is incomplete"):
        forming.require_closed()


def test_market_snapshot_decision_readiness_and_incomplete_tail_protection() -> None:
    t0 = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 15, 12, 5, tzinfo=UTC)
    t2 = datetime(2026, 1, 15, 12, 10, tzinfo=UTC)

    c1 = _make_candle(open_time=t0, is_closed=True)
    c2 = _make_candle(open_time=t1, is_closed=True)
    freshness = DataFreshness(
        as_of=t2,
        latest_bar_time=t2,
        age_seconds=Decimal("0"),
        max_allowed_staleness_seconds=Decimal("30"),
        is_stale=False,
    )

    ready_snapshot = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=t2,
        candles=(c1, c2),
        quality=DataQualityStatus.OK,
        freshness=freshness,
        regime=Regime.UPTREND,
        features={"ema20": Decimal("42080.5"), "adx14": Decimal("28.4")},
    )

    assert ready_snapshot.require_decision_ready() is ready_snapshot
    assert len(ready_snapshot.completed_candles) == 2
    assert ready_snapshot.has_incomplete_tail_candle is False

    # Deep immutability on features mapping
    with pytest.raises(TypeError):
        ready_snapshot.features["ema20"] = Decimal("99999")  # type: ignore[index]

    # Round-trip JSON serialization preserves exact Decimal features
    restored = MarketSnapshot.model_validate_json(ready_snapshot.model_dump_json())
    assert restored.features["ema20"] == Decimal("42080.5")

    # Snapshot with an incomplete forming tail candle is valid for monitoring,
    # excluded from completed_candles, and blocked by require_decision_ready()!
    mid_bar_ts = datetime(2026, 1, 15, 12, 12, tzinfo=UTC)
    forming_tail = _make_candle(open_time=t2, is_closed=False)
    live_tick_snapshot = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=mid_bar_ts,
        candles=(c1, c2, forming_tail),
        quality=DataQualityStatus.INCOMPLETE,
        freshness=DataFreshness(
            as_of=mid_bar_ts,
            latest_bar_time=t2,
            age_seconds=Decimal("120"),
            max_allowed_staleness_seconds=Decimal("300"),
            is_stale=False,
        ),
    )
    assert live_tick_snapshot.has_incomplete_tail_candle is True
    assert live_tick_snapshot.completed_candles == (c1, c2)
    with pytest.raises(IncompleteCandleError, match="is incomplete"):
        live_tick_snapshot.require_decision_ready()


def test_market_snapshot_rejects_leakage_unordered_and_stale_states() -> None:
    t0 = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 15, 12, 5, tzinfo=UTC)
    c1 = _make_candle(open_time=t0, is_closed=True)
    c2 = _make_candle(open_time=t1, is_closed=True)

    # 1. Look-ahead leakage: closed candle close_time (12:10) > snapshot timestamp (12:08)
    early_ts = datetime(2026, 1, 15, 12, 8, tzinfo=UTC)
    with pytest.raises(ValidationError, match="Look-ahead violation"):
        MarketSnapshot(
            symbol="BTC/USDT",
            timeframe=Timeframe.M5,
            timestamp=early_ts,
            candles=(c1, c2),
            quality=DataQualityStatus.OK,
            freshness=DataFreshness(
                as_of=early_ts,
                latest_bar_time=t1,
                age_seconds=Decimal("0"),
                max_allowed_staleness_seconds=Decimal("60"),
                is_stale=False,
            ),
        )

    # 2. Out-of-order candles
    t2 = datetime(2026, 1, 15, 12, 10, tzinfo=UTC)
    ok_freshness = DataFreshness(
        as_of=t2,
        latest_bar_time=t2,
        age_seconds=Decimal("0"),
        max_allowed_staleness_seconds=Decimal("60"),
        is_stale=False,
    )
    with pytest.raises(ValidationError, match="strictly ascending"):
        MarketSnapshot(
            symbol="BTC/USDT",
            timeframe=Timeframe.M5,
            timestamp=t2,
            candles=(c2, c1),
            quality=DataQualityStatus.OK,
            freshness=ok_freshness,
        )

    # 3. Historical unclosed candle followed by another bar
    c1_unclosed = _make_candle(open_time=t0, is_closed=False)
    with pytest.raises(ValidationError, match="Only the final tail candle"):
        MarketSnapshot(
            symbol="BTC/USDT",
            timeframe=Timeframe.M5,
            timestamp=t2,
            candles=(c1_unclosed, c2),
            quality=DataQualityStatus.OK,
            freshness=ok_freshness,
        )

    # 4. Symbol / timeframe mismatch
    eth_candle = _make_candle(symbol="ETH/USDT", open_time=t0)
    with pytest.raises(ValidationError, match="mismatches snapshot symbol"):
        MarketSnapshot(
            symbol="BTC/USDT",
            timeframe=Timeframe.M5,
            timestamp=t2,
            candles=(eth_candle,),
            quality=DataQualityStatus.OK,
            freshness=ok_freshness,
        )

    h1_candle = _make_candle(
        timeframe=Timeframe.H1, open_time=datetime(2026, 1, 15, 11, 0, tzinfo=UTC)
    )
    with pytest.raises(ValidationError, match="mismatches snapshot timeframe"):
        MarketSnapshot(
            symbol="BTC/USDT",
            timeframe=Timeframe.M5,
            timestamp=t2,
            candles=(h1_candle,),
            quality=DataQualityStatus.OK,
            freshness=ok_freshness,
        )

    # 5. Stale / empty / degraded snapshot rejected by require_decision_ready
    empty_snap = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=t2,
        candles=(),
        quality=DataQualityStatus.OK,
        freshness=ok_freshness,
    )
    with pytest.raises(StaleMarketDataError, match="contains no candles"):
        empty_snap.require_decision_ready()

    stale_snap = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=t2,
        candles=(c1, c2),
        quality=DataQualityStatus.STALE,
        freshness=DataFreshness(
            as_of=t2,
            latest_bar_time=t1,
            age_seconds=Decimal("120"),
            max_allowed_staleness_seconds=Decimal("30"),
            is_stale=True,
        ),
    )
    with pytest.raises(StaleMarketDataError, match="is stale"):
        stale_snap.require_decision_ready()

    degraded_snap = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=t2,
        candles=(c1, c2),
        quality=DataQualityStatus.GAP_DETECTED,
        freshness=ok_freshness,
    )
    with pytest.raises(StaleMarketDataError, match="GAP_DETECTED"):
        degraded_snap.require_decision_ready()


def test_data_freshness_invariants() -> None:
    t0 = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    with pytest.raises(ValidationError, match="cannot precede latest_bar_time"):
        DataFreshness(
            as_of=t0,
            latest_bar_time=t0 + timedelta(minutes=1),
            age_seconds=Decimal("0"),
            max_allowed_staleness_seconds=Decimal("30"),
            is_stale=False,
        )
    with pytest.raises(ValidationError, match="is_stale must be True"):
        DataFreshness(
            as_of=t0,
            latest_bar_time=t0,
            age_seconds=Decimal("65"),
            max_allowed_staleness_seconds=Decimal("60"),
            is_stale=False,
        )
