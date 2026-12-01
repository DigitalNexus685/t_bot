"""Stage 2.1 Decimal input hardening: bounds, exponents, scale, precision, arithmetic, CSV."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from tradingbot.config import RiskConfig
from tradingbot.data import (
    DatasetConfigError,
    DatasetValidationError,
    IssueCode,
    load_dataset_configs,
)
from tradingbot.domain import (
    DEFAULT_DECIMAL_LIMITS,
    Candle,
    DataSourceType,
    DecimalBoundsError,
    DecimalLimits,
    DomainValidationError,
    ExactDecimal,
    ExecutionReport,
    MarketSnapshot,
    NonNegativeDecimal,
    OrderSide,
    OrderStatus,
    OrderType,
    PositiveDecimal,
    Timeframe,
    exact_add,
    exact_sum,
    parse_exact_decimal,
    validate_decimal_bounds,
)
from tradingbot.domain.primitives import _echo
from unit.data_support import BASE_OPEN, clean_lines, csv_line, load_lines, open_at

NARROW = DecimalLimits(max_precision=10, max_scale=2)


# --------------------------------------------------------------------------- limits model


def test_default_limits_are_documented_digit_bounds() -> None:
    assert DEFAULT_DECIMAL_LIMITS.max_precision == 36
    assert DEFAULT_DECIMAL_LIMITS.max_scale == 18
    assert DEFAULT_DECIMAL_LIMITS.max_integer_digits == 18
    assert DEFAULT_DECIMAL_LIMITS.max_input_length == 128


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_precision": 5, "max_scale": 6},
        {"max_precision": 0},
        {"max_scale": -1},
        {"max_precision": 65},
        {"max_input_length": 7},
        {"max_input_length": 513},
        {"unknown": 1},
    ],
)
def test_limits_model_rejects_invalid_configuration(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        DecimalLimits(**kwargs)


def test_limits_model_is_frozen() -> None:
    with pytest.raises(ValidationError):
        DEFAULT_DECIMAL_LIMITS.max_scale = 40  # type: ignore[misc]


def test_require_within_accepts_narrower_and_rejects_wider_limits() -> None:
    assert NARROW.require_within(DEFAULT_DECIMAL_LIMITS) is NARROW
    assert DEFAULT_DECIMAL_LIMITS.require_within(DEFAULT_DECIMAL_LIMITS) is DEFAULT_DECIMAL_LIMITS
    for wider in (
        DecimalLimits(max_precision=40, max_scale=18),
        DecimalLimits(max_precision=36, max_scale=10),
        DecimalLimits(max_precision=36, max_scale=19),
        DecimalLimits(max_input_length=256),
    ):
        with pytest.raises(ValueError, match="wider than the domain ceiling"):
            wider.require_within(DEFAULT_DECIMAL_LIMITS)


# --------------------------------------------------------------------------- pathological inputs


@pytest.mark.parametrize(
    "value",
    [
        "1e999999",
        "1E+999999",
        "-1e999999",
        "1e129",
        "1e19",
        "9e18",
        Decimal("1E+999999"),
        Decimal("-1E+999999"),
        Decimal("1E+500"),
    ],
)
def test_extremely_large_exponents_are_rejected(value: object) -> None:
    with pytest.raises(DecimalBoundsError):
        parse_exact_decimal(value)


@pytest.mark.parametrize(
    "value",
    [
        "1e-999999",
        "1E-999999",
        "-1e-999999",
        "1e-129",
        "1e-19",
        "1.2e-18",
        Decimal("1E-999999"),
        Decimal("1E-500"),
        Decimal("0E-999999"),
        Decimal("0E+999999"),
    ],
)
def test_extremely_small_exponents_are_rejected(value: object) -> None:
    with pytest.raises(DecimalBoundsError):
        parse_exact_decimal(value)


@pytest.mark.parametrize(
    "value",
    ["1e99999999999999999999", "1E+9999999999999999999999", "1e-99999999999999999999"],
)
def test_unrepresentable_exponents_are_rejected_as_invalid(value: str) -> None:
    with pytest.raises(ValueError, match="Invalid Decimal string"):
        parse_exact_decimal(value)


def test_oversized_inputs_are_rejected_before_conversion() -> None:
    with pytest.raises(DecimalBoundsError, match="longer than the limit"):
        parse_exact_decimal("1" * 500)
    with pytest.raises(DecimalBoundsError, match="longer than the limit"):
        parse_exact_decimal("0." + "0" * 200 + "1")
    with pytest.raises(DecimalBoundsError, match="digits; the input limit"):
        parse_exact_decimal(Decimal("1" * 200))
    with pytest.raises(DecimalBoundsError, match="Integer exceeds"):
        parse_exact_decimal(10**100_000)


@pytest.mark.parametrize("value", [1e22, 1e-19, -1e30, 1.5e-25])
def test_pathological_floats_are_rejected(value: float) -> None:
    with pytest.raises(DecimalBoundsError):
        parse_exact_decimal(value)


# --------------------------------------------------------------------------- boundaries


def test_scale_boundary_is_inclusive() -> None:
    assert parse_exact_decimal("0.000000000000000001") == Decimal("1E-18")
    assert parse_exact_decimal("1.123456789012345678") == Decimal("1.123456789012345678")
    with pytest.raises(DecimalBoundsError, match="scale of 19"):
        parse_exact_decimal("0.0000000000000000001")
    with pytest.raises(DecimalBoundsError, match="scale of 19"):
        parse_exact_decimal("1.1234567890123456789")


def test_integer_digit_boundary_is_inclusive() -> None:
    assert parse_exact_decimal("999999999999999999") == Decimal(10**18 - 1)
    assert parse_exact_decimal(10**18 - 1) == Decimal(10**18 - 1)
    assert parse_exact_decimal("1e17") == Decimal("1E+17")
    with pytest.raises(DecimalBoundsError, match="19 digits"):
        parse_exact_decimal("1000000000000000000")
    with pytest.raises(DecimalBoundsError, match="Integer exceeds"):
        parse_exact_decimal(10**18)
    with pytest.raises(DecimalBoundsError, match="19 digits"):
        parse_exact_decimal("1e18")


def test_full_precision_boundary_is_inclusive() -> None:
    widest = "999999999999999999.999999999999999999"
    assert parse_exact_decimal(widest) == Decimal(widest)
    with pytest.raises(DecimalBoundsError):
        parse_exact_decimal("1" + widest)
    with pytest.raises(DecimalBoundsError):
        parse_exact_decimal(widest + "9")


def test_trailing_zeros_do_not_count_toward_scale_or_precision() -> None:
    value = parse_exact_decimal("1.500000000000000000000000")
    assert value == Decimal("1.5")
    assert str(value) == "1.500000000000000000000000"  # representation preserved exactly
    assert parse_exact_decimal("10e-19") == Decimal("1E-18")


def test_zero_in_any_reasonable_representation_is_valid() -> None:
    for text in ("0", "0.0", "0.000000000000000000", "-0", "0E-18", "0E+18", "00"):
        assert parse_exact_decimal(text) == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12.500", Decimal("12.500")),
        ("0.00000001", Decimal("0.00000001")),
        ("0.000000000001", Decimal("1E-12")),
        ("123456.789", Decimal("123456.789")),
        ("1e3", Decimal("1E+3")),
        ("  42  ", Decimal(42)),
        ("-7.25", Decimal("-7.25")),
        ("1000000000000000", Decimal(10**15)),
    ],
)
def test_realistic_values_pass_unchanged(text: str, expected: Decimal) -> None:
    parsed = parse_exact_decimal(text)
    assert isinstance(parsed, Decimal)
    assert parsed == expected
    assert parsed.as_tuple() == expected.as_tuple()


def test_non_string_scalars_still_parse_exactly() -> None:
    assert parse_exact_decimal(0.005) == Decimal("0.005")
    assert parse_exact_decimal(42) == Decimal(42)
    assert parse_exact_decimal(Decimal("1.10")) == Decimal("1.10")
    assert str(parse_exact_decimal(Decimal("1.10"))) == "1.10"
    assert parse_exact_decimal(1e-7) == Decimal("1E-7")


def test_custom_limits_apply_to_parsing() -> None:
    assert parse_exact_decimal("12345678.12", NARROW) == Decimal("12345678.12")
    with pytest.raises(DecimalBoundsError, match="scale of 3"):
        parse_exact_decimal("1.123", NARROW)
    with pytest.raises(DecimalBoundsError, match="9 digits"):
        parse_exact_decimal("123456789", NARROW)
    with pytest.raises(DecimalBoundsError, match="Integer exceeds"):
        parse_exact_decimal(10**8, NARROW)
    assert validate_decimal_bounds(Decimal("99999999.99"), NARROW) == Decimal("99999999.99")


def test_validate_decimal_bounds_rejects_non_finite_directly() -> None:
    for non_finite in (Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity")):
        with pytest.raises(DecimalBoundsError, match="finite"):
            validate_decimal_bounds(non_finite)


# --------------------------------------------------------------------------- error handling


def test_bounds_error_is_a_domain_validation_error_and_value_error() -> None:
    with pytest.raises(DecimalBoundsError) as excinfo:
        parse_exact_decimal("1e999999")
    assert isinstance(excinfo.value, DomainValidationError)
    assert isinstance(excinfo.value, ValueError)


def test_error_messages_never_echo_pathological_input() -> None:
    giant = "7" * 300
    with pytest.raises(DecimalBoundsError) as bounds:
        parse_exact_decimal(giant)
    assert giant not in str(bounds.value)
    assert len(str(bounds.value)) < 120

    with pytest.raises(ValueError, match="Invalid Decimal string") as invalid:
        parse_exact_decimal("not-a-number-" * 8)
    assert len(str(invalid.value)) < 80

    with pytest.raises(DecimalBoundsError) as exponent:
        parse_exact_decimal("1e999999")
    assert "999999" not in str(exponent.value)


def test_echo_helper_truncates_strings_and_hides_other_types() -> None:
    assert _echo("short") == "'short'"
    assert _echo("x" * 100) == repr("x" * 24 + "...")
    assert _echo(object()) == "<object>"


# --------------------------------------------------------------------------- model integration


@pytest.mark.parametrize("annotation", [ExactDecimal, PositiveDecimal, NonNegativeDecimal])
def test_domain_decimal_types_enforce_bounds(annotation: Any) -> None:
    adapter: TypeAdapter[Decimal] = TypeAdapter(annotation)
    assert adapter.validate_python("1.5") == Decimal("1.5")
    for bad in ("1e999999", "1e-999999", "0.0000000000000000001", 10**18):
        with pytest.raises(ValidationError):
            adapter.validate_python(bad)


def _candle_kwargs(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "symbol": "BTC/USDT",
        "timeframe": Timeframe.M5,
        "open_time": BASE_OPEN,
        "close_time": BASE_OPEN + timedelta(minutes=5),
        "open": "100",
        "high": "101",
        "low": "99",
        "close": "100.5",
        "volume": "1",
        "is_closed": True,
        "source_type": DataSourceType.SYNTHETIC,
    }
    values.update(overrides)
    return values


@pytest.mark.parametrize("field", ["open", "high", "low", "close", "volume"])
@pytest.mark.parametrize("bad", ["1e999999", "1e-999999"])
def test_candle_rejects_pathological_decimals(field: str, bad: str) -> None:
    with pytest.raises(ValidationError, match="Decimal"):
        Candle(**_candle_kwargs(**{field: bad}))


def test_candle_still_accepts_small_and_large_realistic_values() -> None:
    candle = Candle(
        **_candle_kwargs(
            open="0.00000001",
            high="0.00000002",
            low="0.00000001",
            close="0.00000002",
            volume="123456789012",
        )
    )
    assert candle.volume == Decimal("123456789012")


def test_feature_map_rejects_pathological_values() -> None:
    kwargs = _candle_kwargs()
    candle = Candle(**kwargs)
    freshness = {
        "as_of": candle.close_time,
        "latest_bar_time": candle.close_time,
        "age_seconds": "0",
        "max_allowed_staleness_seconds": "300",
        "is_stale": False,
    }
    snapshot_kwargs: dict[str, Any] = {
        "symbol": "BTC/USDT",
        "timeframe": Timeframe.M5,
        "timestamp": candle.close_time,
        "candles": (candle,),
        "quality": "OK",
        "freshness": freshness,
    }
    assert MarketSnapshot(**snapshot_kwargs, features={"ema": "1.5"}).features["ema"] == Decimal(
        "1.5"
    )
    with pytest.raises(ValidationError, match=r"exponent|scale|digits"):
        MarketSnapshot(**snapshot_kwargs, features={"ema": "1e999999"})


# --------------------------------------------------------------------------- exact arithmetic


def test_exact_add_and_sum_are_exact_for_bounded_values() -> None:
    assert exact_add(Decimal("0.1"), Decimal("0.2")) == Decimal("0.3")
    big = Decimal("999999999999999998.999999999999999999")
    assert exact_add(big, Decimal("0.000000000000000001")) == Decimal("999999999999999999")
    assert exact_sum(Decimal("0.1") for _ in range(10)) == Decimal(1)
    assert exact_sum([]) == Decimal(0)


def test_exact_arithmetic_rejects_results_outside_bounds() -> None:
    top = Decimal(10**18 - 1)
    with pytest.raises(DecimalBoundsError, match="19 digits"):
        exact_add(top, Decimal(1))
    with pytest.raises(DecimalBoundsError, match="19 digits"):
        exact_sum([top, Decimal(1)])


def test_exact_arithmetic_never_rounds_silently() -> None:
    huge, tiny = Decimal("1E+100"), Decimal("1E-100")
    # The default context silently discards the tiny addend; the financial context raises.
    assert huge + tiny == huge
    with pytest.raises(DecimalBoundsError, match="exactly"):
        exact_add(huge, tiny)
    with pytest.raises(DecimalBoundsError, match="exactly"):
        exact_sum([huge, tiny])
    with pytest.raises(DecimalBoundsError):
        exact_add(Decimal("Infinity"), Decimal(1))
    with pytest.raises(DecimalBoundsError):
        exact_add(Decimal("NaN"), Decimal(1))


def test_execution_report_reconciliation_uses_exact_arithmetic() -> None:
    kwargs: dict[str, Any] = {
        "order_id": "o1",
        "intent_id": "i1",
        "idempotency_key": "k1",
        "symbol": "BTC/USDT",
        "side": OrderSide.BUY,
        "order_type": OrderType.MARKET,
        "status": OrderStatus.CREATED,
        "ordered_quantity": "0.3",
        "filled_quantity": "0",
        "remaining_quantity": "0.3",
        "timestamp": BASE_OPEN,
    }
    ExecutionReport(**kwargs)
    # 0.1 + 0.2 is exactly 0.3 for Decimal; a one-unit-in-the-last-place difference must fail.
    with pytest.raises(ValidationError, match="conservation"):
        ExecutionReport(**{**kwargs, "remaining_quantity": "0.299999999999999999"})
    with pytest.raises(ValidationError):
        ExecutionReport(**{**kwargs, "ordered_quantity": "1e999999", "remaining_quantity": "0"})


# --------------------------------------------------------------------------- Stage 0 config


@pytest.mark.parametrize("bad", ["1e-999999", "1e999999", "0.0000000000000000001", "1e-19"])
def test_config_decimals_reject_pathological_values(bad: str) -> None:
    with pytest.raises(ValidationError, match=r"Decimal|scale|digits|exponent"):
        RiskConfig(risk_fraction=bad)


def test_config_decimals_still_accept_defaults() -> None:
    assert RiskConfig().risk_fraction == Decimal("0.0025")
    assert RiskConfig(risk_fraction="0.001").risk_fraction == Decimal("0.001")


# --------------------------------------------------------------------------- CSV pipeline


@pytest.mark.parametrize(
    ("overrides", "column"),
    [
        ({"open_": "1e999999", "high": "1e999999"}, "open"),
        ({"high": "1e999999"}, "high"),
        ({"low": "1e-999999"}, "low"),
        ({"close": "1E+999999"}, "close"),
        ({"volume": "1e-999999"}, "volume"),
        ({"volume": "1e999999"}, "volume"),
        ({"close": "0.0000000000000000001"}, "close"),
        ({"volume": "1000000000000000000"}, "volume"),
        ({"close": "9" * 300}, "close"),
    ],
    ids=[
        "open_huge",
        "high_huge",
        "low_tiny",
        "close_huge_upper",
        "volume_tiny",
        "volume_huge",
        "scale_19",
        "int_19_digits",
        "very_long",
    ],
)
def test_csv_rejects_pathological_decimals(
    tmp_path: Path, overrides: dict[str, str], column: str
) -> None:
    with pytest.raises(DatasetValidationError) as excinfo:
        load_lines(tmp_path, [csv_line(0), csv_line(1, **overrides)])
    first = excinfo.value.report.errors[0]
    assert first.code is IssueCode.DECIMAL_OUT_OF_BOUNDS
    assert first.row_number == 3
    assert first.column == column
    assert first.raw_value is not None
    assert len(first.raw_value) <= 70
    assert len(first.message) < 200
    assert "9" * 100 not in first.message
    assert excinfo.value.report.valid_rows == 1


def test_csv_pathological_rows_are_reported_in_diagnostic_mode(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(1, close="1e999999"), csv_line(2), csv_line(3, volume="1e-30")]
    result = load_lines(tmp_path, lines, strict=False)
    report = result.report
    assert [issue.code for issue in report.errors] == [IssueCode.DECIMAL_OUT_OF_BOUNDS] * 2
    assert [issue.row_number for issue in report.errors] == [3, 5]
    assert (report.valid_rows, report.invalid_rows) == (2, 2)
    assert all(isinstance(candle.open, Decimal) for candle in result.candles)


def test_csv_unicode_digits_are_not_plain_decimals(tmp_path: Path) -> None:
    with pytest.raises(DatasetValidationError) as excinfo:
        load_lines(tmp_path, [csv_line(0, close="\u0661\u0660\u0660")])
    assert excinfo.value.report.errors[0].code is IssueCode.INVALID_DECIMAL


def test_csv_realistic_extremes_still_load_exactly(tmp_path: Path) -> None:
    line = csv_line(
        0,
        open_="0.00000001",
        high="0.00000003",
        low="0.00000001",
        close="0.00000002",
        volume="999999999999999999",
    )
    result = load_lines(tmp_path, [line, *clean_lines(1, start=1)])
    first = result.candles[0]
    assert first.close == Decimal("0.00000002")
    assert first.volume == Decimal(10**18 - 1)
    assert result.report.error_count == 0


def test_csv_dataset_limits_can_be_narrowed_per_price_and_volume(tmp_path: Path) -> None:
    config_limits: dict[str, Any] = {
        "price_limits": {"max_precision": 10, "max_scale": 2},
        "volume_limits": {"max_precision": 12, "max_scale": 4},
    }
    ok = csv_line(0, open_="100.12", high="100.12", low="100.12", close="100.12", volume="1.2345")
    assert len(load_lines(tmp_path, [ok], **config_limits).candles) == 1

    bad_price = csv_line(0, close="100.123", high="101")
    with pytest.raises(DatasetValidationError) as price_error:
        load_lines(tmp_path, [bad_price], **config_limits)
    assert price_error.value.report.errors[0].code is IssueCode.DECIMAL_OUT_OF_BOUNDS
    assert price_error.value.report.errors[0].column == "close"

    with pytest.raises(DatasetValidationError) as volume_error:
        load_lines(tmp_path, [csv_line(0, volume="1.23456")], **config_limits)
    assert volume_error.value.report.errors[0].column == "volume"


@pytest.mark.parametrize("field", ["price_limits", "volume_limits"])
def test_dataset_limits_cannot_exceed_domain_ceiling(tmp_path: Path, field: str) -> None:
    overrides: dict[str, Any] = {field: {"max_precision": 40, "max_scale": 18}}
    with pytest.raises(ValidationError, match="wider than the domain ceiling"):
        load_lines(tmp_path, clean_lines(1), **overrides)


def test_dataset_limits_load_from_yaml(tmp_path: Path) -> None:
    yaml_file = tmp_path / "datasets.yaml"
    yaml_file.write_text(
        "datasets:\n"
        "  - path: a.csv\n"
        "    symbol: BTC/USDT\n"
        "    timeframe: 5m\n"
        "    source_type: SYNTHETIC\n"
        "    price_limits: {max_precision: 12, max_scale: 4}\n",
        encoding="utf-8",
    )
    (config,) = load_dataset_configs(yaml_file)
    assert config.price_limits.max_scale == 4
    assert config.volume_limits == DEFAULT_DECIMAL_LIMITS

    yaml_file.write_text(
        yaml_file.read_text(encoding="utf-8").replace("max_precision: 12", "max_precision: 50"),
        encoding="utf-8",
    )
    with pytest.raises(DatasetConfigError, match="domain ceiling"):
        load_dataset_configs(yaml_file)


def test_pipeline_regression_clean_dataset_unchanged(tmp_path: Path) -> None:
    result = load_lines(tmp_path, clean_lines(5))
    assert result.is_clean
    assert result.candles[0].open == Decimal("100.10")
    assert result.candles[-1].open_time == open_at(4)
