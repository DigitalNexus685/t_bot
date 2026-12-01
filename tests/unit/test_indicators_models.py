"""Stage 3 indicator spec and result model tests."""

from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from tradingbot.domain import Timeframe
from tradingbot.indicators import (
    MAX_BOLLINGER_MULTIPLIER,
    MAX_PERIOD,
    AdxSpec,
    AtrSpec,
    BollingerSpec,
    EmaSpec,
    IndicatorNotReadyError,
    IndicatorPoint,
    IndicatorSeries,
    IndicatorSpec,
    IndicatorStatus,
    RsiSpec,
    SmaSpec,
    describe_spec,
)
from unit.data_support import BASE_OPEN, STEP


def _ready(index: int, **values: str) -> IndicatorPoint:
    return IndicatorPoint(
        open_time=BASE_OPEN + index * STEP,
        status=IndicatorStatus.READY,
        values={name: Decimal(value) for name, value in values.items()},
    )


def _warmup(index: int) -> IndicatorPoint:
    return IndicatorPoint(open_time=BASE_OPEN + index * STEP, status=IndicatorStatus.WARMUP)


def _series(spec: Any, points: tuple[IndicatorPoint, ...]) -> IndicatorSeries:
    return IndicatorSeries(symbol="BTC/USDT", timeframe=Timeframe.M5, spec=spec, points=points)


# --------------------------------------------------------------------------- specs


@pytest.mark.parametrize(
    ("spec", "min_candles", "names"),
    [
        (SmaSpec(period=20), 20, ("value",)),
        (EmaSpec(period=20), 20, ("value",)),
        (RsiSpec(period=14), 15, ("value",)),
        (AtrSpec(period=14), 15, ("value",)),
        (AdxSpec(period=14), 28, ("adx", "plus_di", "minus_di")),
        (BollingerSpec(period=20, multiplier=Decimal(2)), 20, ("middle", "upper", "lower")),
    ],
)
def test_spec_minimum_candles_and_value_names(
    spec: Any, min_candles: int, names: tuple[str, ...]
) -> None:
    assert spec.min_candles == min_candles
    assert spec.value_names == names


@pytest.mark.parametrize("spec_type", [SmaSpec, EmaSpec, RsiSpec, AtrSpec, AdxSpec])
@pytest.mark.parametrize("bad", [0, -1, MAX_PERIOD + 1, True, 14.0, "14", None])
def test_invalid_periods_are_rejected(spec_type: Any, bad: object) -> None:
    with pytest.raises(ValidationError):
        spec_type(period=bad)


@pytest.mark.parametrize(
    ("spec_type", "kwargs"),
    [
        (RsiSpec, {}),
        (AdxSpec, {}),
        (BollingerSpec, {"multiplier": Decimal(2)}),
    ],
)
def test_period_one_is_degenerate_for_rsi_adx_and_bollinger(
    spec_type: Any, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError, match="greater than or equal to 2"):
        spec_type(period=1, **kwargs)
    assert spec_type(period=2, **kwargs).period == 2


def test_period_one_is_valid_for_sma_ema_atr() -> None:
    assert SmaSpec(period=1).min_candles == 1
    assert EmaSpec(period=1).min_candles == 1
    assert AtrSpec(period=1).min_candles == 2
    assert SmaSpec(period=MAX_PERIOD).period == MAX_PERIOD


@pytest.mark.parametrize(
    "bad", [0, -1, "-2", Decimal("10.0001"), True, "NaN", Decimal("Infinity"), "1e999999", None]
)
def test_invalid_bollinger_multipliers_are_rejected(bad: object) -> None:
    with pytest.raises(ValidationError):
        BollingerSpec(period=20, multiplier=bad)


def test_bollinger_multiplier_bounds_and_exactness() -> None:
    assert BollingerSpec(period=20, multiplier=MAX_BOLLINGER_MULTIPLIER).multiplier == 10
    spec = BollingerSpec(period=20, multiplier="2.5")
    assert spec.multiplier == Decimal("2.5")
    assert isinstance(spec.multiplier, Decimal)


def test_specs_are_frozen_and_forbid_extra_fields() -> None:
    spec = SmaSpec(period=5)
    with pytest.raises(ValidationError):
        spec.period = 6  # type: ignore[misc]
    with pytest.raises(ValidationError):
        SmaSpec(period=5, price="open")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        SmaSpec(period=5, indicator="EMA")


def test_describe_spec_labels() -> None:
    assert describe_spec(SmaSpec(period=20)) == "SMA(20)"
    assert describe_spec(AdxSpec(period=14)) == "ADX(14)"
    assert describe_spec(BollingerSpec(period=20, multiplier=Decimal("2.5"))) == (
        "BOLLINGER(20, 2.5)"
    )


def test_spec_union_round_trips_through_json_by_discriminator() -> None:
    adapter: TypeAdapter[Any] = TypeAdapter(IndicatorSpec)
    for spec in (
        SmaSpec(period=3),
        EmaSpec(period=3),
        RsiSpec(period=3),
        AtrSpec(period=3),
        AdxSpec(period=3),
        BollingerSpec(period=3, multiplier=Decimal("1.5")),
    ):
        restored = adapter.validate_json(adapter.dump_json(spec))
        assert restored == spec
        assert type(restored) is type(spec)
    with pytest.raises(ValidationError):
        adapter.validate_python({"indicator": "MACD", "period": 3})


# --------------------------------------------------------------------------- points


def test_warmup_point_carries_no_values_and_cannot_be_required_ready() -> None:
    point = _warmup(0)
    assert not point.is_ready
    assert dict(point.values) == {}
    with pytest.raises(IndicatorNotReadyError, match="warm-up"):
        point.require_ready()


def test_ready_point_requires_values_and_returns_itself() -> None:
    point = _ready(0, value="1.5")
    assert point.require_ready() is point
    with pytest.raises(ValidationError, match="READY points must carry values"):
        IndicatorPoint(open_time=BASE_OPEN, status=IndicatorStatus.READY)
    with pytest.raises(ValidationError, match="WARMUP points must not carry values"):
        IndicatorPoint(
            open_time=BASE_OPEN,
            status=IndicatorStatus.WARMUP,
            values={"value": Decimal(0)},
        )


def test_point_rejects_naive_time_and_pathological_values() -> None:
    naive = BASE_OPEN.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        IndicatorPoint(open_time=naive, status=IndicatorStatus.WARMUP)
    with pytest.raises(ValidationError):
        _ready(0, value="1e999999")


def test_point_values_are_read_only() -> None:
    point = _ready(0, value="1.5")
    with pytest.raises(TypeError):
        point.values["value"] = Decimal(2)  # type: ignore[index]
    with pytest.raises(ValidationError):
        point.status = IndicatorStatus.WARMUP  # type: ignore[misc]


# --------------------------------------------------------------------------- series


def test_valid_series_properties() -> None:
    series = _series(SmaSpec(period=2), (_warmup(0), _ready(1, value="1"), _ready(2, value="2")))
    assert series.warmup_candles == 1
    assert series.latest.values["value"] == 2
    assert series.latest_as_of == BASE_OPEN + 3 * STEP
    assert len(series.ready_points) == 2
    assert series.require_latest_ready() is series.latest


def test_series_entirely_in_warmup_cannot_be_required_ready() -> None:
    series = _series(SmaSpec(period=5), (_warmup(0), _warmup(1)))
    assert series.ready_points == ()
    with pytest.raises(IndicatorNotReadyError):
        series.require_latest_ready()


@pytest.mark.parametrize(
    ("points", "message"),
    [
        ((), "at least one point"),
        ((_ready(0, value="1"), _ready(1, value="1")), "inconsistent with the"),
        ((_warmup(0), _warmup(1), _ready(2, value="1")), "inconsistent with the"),
        ((_warmup(0), _ready(2, value="1")), "contiguous"),
        ((_warmup(0), _ready(1, adx="1")), "must equal"),
        ((_warmup(0), _ready(1, value="1", extra="2")), "must equal"),
    ],
    ids=[
        "empty",
        "missing_warmup",
        "extra_warmup",
        "gap",
        "wrong_names",
        "extra_names",
    ],
)
def test_series_invariants_are_enforced(points: tuple[IndicatorPoint, ...], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _series(SmaSpec(period=2), points)


def test_series_json_round_trip_uses_exact_decimal_strings() -> None:
    series = _series(
        BollingerSpec(period=2, multiplier=Decimal("2.5")),
        (
            _warmup(0),
            _ready(1, middle="100.500000000000000000", upper="103", lower="98"),
        ),
    )
    payload = series.model_dump_json()
    assert '"100.500000000000000000"' in payload
    restored = IndicatorSeries.model_validate_json(payload)
    assert restored == series
    assert restored.latest.values["middle"] == Decimal("100.5")
    assert restored.latest_as_of == BASE_OPEN + 2 * STEP


def test_series_is_immutable() -> None:
    series = _series(SmaSpec(period=1), (_ready(0, value="1"),))
    with pytest.raises(ValidationError):
        series.symbol = "ETH/USDT"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        series.points.append(_ready(1, value="1"))  # type: ignore[attr-defined]
