"""Stage 2 CSV loader tests: parsing, validation, policies, and reporting."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.data import (
    DataQualityReport,
    DatasetFileError,
    DatasetLoadResult,
    DatasetValidationError,
    IncompleteCandlePolicy,
    IssueCode,
    IssueSeverity,
    ValidationIssue,
    load_historical_csv,
)
from tradingbot.domain import DataQualityStatus, DataSourceType, Timeframe
from unit.data_support import (
    BASE_OPEN,
    CSV_HEADER,
    STEP,
    clean_lines,
    csv_line,
    iso_z,
    load_lines,
    make_config,
    open_at,
    write_csv,
)


def _codes(issues: Sequence[ValidationIssue]) -> list[IssueCode]:
    return [issue.code for issue in issues]


def _strict_failure(tmp_path: Path, lines: list[str], **overrides: Any) -> DataQualityReport:
    with pytest.raises(DatasetValidationError) as excinfo:
        load_lines(tmp_path, lines, **overrides)
    return excinfo.value.report


# --------------------------------------------------------------------------- happy path


def test_clean_dataset_loads_exactly(tmp_path: Path) -> None:
    result = load_lines(tmp_path, clean_lines(3))
    report = result.report
    assert result.is_clean
    assert report.status is DataQualityStatus.OK
    assert (report.rows_read, report.valid_rows, report.invalid_rows) == (3, 3, 0)
    assert report.closed_candle_count == 3
    assert report.incomplete_candle_count == 0
    assert report.first_candle_time == open_at(0)
    assert report.last_candle_time == open_at(2)
    assert report.source_file == "data.csv"
    assert report.symbol == "BTC/USDT"
    assert report.timeframe is Timeframe.M5
    assert report.gap_count == 0
    first = result.candles[0]
    assert first.open == Decimal("100.10")
    assert first.high == Decimal("100.90")
    assert first.volume == Decimal("12.500")
    assert first.open_time == BASE_OPEN
    assert first.close_time == BASE_OPEN + STEP
    assert first.source_type is DataSourceType.SYNTHETIC
    assert first.is_closed is True


def test_report_hash_matches_file_and_loading_is_deterministic(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    load_lines(tmp_path, clean_lines(4))
    first = load_historical_csv(make_config(path))
    second = load_historical_csv(make_config(path))
    assert first == second
    assert first.report.model_dump_json() == second.report.model_dump_json()
    assert first.report.file_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_report_round_trips_through_json(tmp_path: Path) -> None:
    result = load_lines(tmp_path, [csv_line(0), csv_line(3)])
    restored = DataQualityReport.model_validate_json(result.report.model_dump_json())
    assert restored == result.report
    assert restored.gaps[0].missing_count == 2


def test_offset_timestamps_are_normalized_to_utc(tmp_path: Path) -> None:
    line = csv_line(
        0,
        open_time="2026-01-15T14:00:00+02:00",
        close_time="2026-01-15T14:05:00+02:00",
    )
    result = load_lines(tmp_path, [line])
    assert result.candles[0].open_time == datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    assert result.candles[0].open_time.utcoffset() == timedelta(0)


def test_bom_and_crlf_and_quoted_fields_are_accepted(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    text = "\r\n".join([CSV_HEADER, '"BTC/USDT",5m,' + csv_line(0).split(",", 2)[2]]) + "\r\n"
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    result = load_historical_csv(make_config(path))
    assert result.report.valid_rows == 1
    assert result.report.status is DataQualityStatus.OK


def test_boolean_flags_accept_documented_spellings(tmp_path: Path) -> None:
    lines = [
        csv_line(0, is_closed="TRUE"),
        csv_line(1, is_closed="1"),
        csv_line(2, is_closed="True"),
    ]
    assert load_lines(tmp_path, lines).report.closed_candle_count == 3


def test_scientific_notation_and_zero_volume_are_exact(tmp_path: Path) -> None:
    result = load_lines(
        tmp_path, [csv_line(0, volume="0", open_="1e3", high="1e3", low="9.9E2", close="1e3")]
    )
    assert result.candles[0].open == Decimal("1000")
    assert result.candles[0].low == Decimal("990")
    assert result.candles[0].volume == Decimal(0)


# --------------------------------------------------------------------------- file level


def test_missing_file_raises_file_error(tmp_path: Path) -> None:
    with pytest.raises(DatasetFileError, match="not found"):
        load_historical_csv(make_config(tmp_path / "absent.csv"))


def test_unreadable_file_raises_file_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_csv(tmp_path / "data.csv", clean_lines(1))

    def _deny(_self: Path) -> bytes:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_bytes", _deny)
    with pytest.raises(DatasetFileError, match="could not be read"):
        load_historical_csv(make_config(path))


def test_invalid_utf8_raises_file_error(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(DatasetFileError, match="UTF-8"):
        load_historical_csv(make_config(path))


def test_directory_named_like_csv_is_not_a_file(tmp_path: Path) -> None:
    folder = tmp_path / "folder.csv"
    folder.mkdir()
    with pytest.raises(DatasetFileError):
        load_historical_csv(make_config(folder))


def test_empty_file_reports_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("", encoding="utf-8")
    with pytest.raises(DatasetValidationError) as excinfo:
        load_historical_csv(make_config(path))
    report = excinfo.value.report
    assert _codes(report.errors) == [IssueCode.EMPTY_FILE]
    assert report.status is DataQualityStatus.INVALID
    assert report.rows_read == 0


def test_blank_only_file_reports_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("\n\n", encoding="utf-8")
    result = load_historical_csv(make_config(path, strict=False))
    assert IssueCode.EMPTY_FILE in _codes(result.report.errors)
    assert result.report.warning_count == 2


def test_header_only_file_reports_empty_dataset(tmp_path: Path) -> None:
    report = _strict_failure(tmp_path, [])
    assert _codes(report.errors) == [IssueCode.EMPTY_DATASET]
    assert report.valid_rows == 0
    assert report.first_candle_time is None


def test_blank_lines_are_warned_but_not_counted_or_degrading(tmp_path: Path) -> None:
    result = load_lines(tmp_path, [csv_line(0), "", csv_line(1)])
    report = result.report
    assert report.rows_read == 2
    assert _codes(report.warnings) == [IssueCode.BLANK_LINE]
    assert report.warnings[0].row_number == 3
    assert report.status is DataQualityStatus.OK


def test_unknown_columns_warn_without_degrading(tmp_path: Path) -> None:
    lines = [f"{csv_line(index)},extra" for index in range(2)]
    result = load_lines(tmp_path, lines, header=CSV_HEADER + ",note")
    assert _codes(result.report.warnings) == [IssueCode.UNKNOWN_COLUMN]
    assert result.report.status is DataQualityStatus.OK


# --------------------------------------------------------------------------- header


def test_missing_required_column_stops_loading(tmp_path: Path) -> None:
    header = CSV_HEADER.replace(",volume", "")
    report = _strict_failure(tmp_path, [csv_line(0)], header=header)
    assert _codes(report.errors) == [IssueCode.MISSING_COLUMN]
    assert report.errors[0].column == "volume"
    assert report.errors[0].row_number == 1
    assert report.rows_read == 0


def test_duplicate_column_is_an_error(tmp_path: Path) -> None:
    report = _strict_failure(tmp_path, [csv_line(0)], header=CSV_HEADER + ",open")
    assert IssueCode.DUPLICATE_COLUMN in _codes(report.errors)


def test_labels_are_optional_and_supplied_by_config(tmp_path: Path) -> None:
    header = ",".join(CSV_HEADER.split(",")[2:])
    lines = [",".join(csv_line(index).split(",")[2:]) for index in range(2)]
    result = load_lines(tmp_path, lines, header=header)
    assert result.report.valid_rows == 2
    assert {candle.symbol for candle in result.candles} == {"BTC/USDT"}


def test_custom_schema_mapping_with_labels_disabled(tmp_path: Path) -> None:
    header = "ts,te,o,h,l,c,v,final"
    lines = [",".join(csv_line(index).split(",")[2:]) for index in range(2)]
    schema = {
        "open_time": "ts",
        "close_time": "te",
        "open": "o",
        "high": "h",
        "low": "l",
        "close": "c",
        "volume": "v",
        "is_closed": "final",
        "symbol": None,
        "timeframe": None,
    }
    result = load_lines(tmp_path, lines, header=header, csv_schema=schema)
    assert result.report.valid_rows == 2


def test_symbol_and_timeframe_mismatches_are_rejected(tmp_path: Path) -> None:
    lines = [
        csv_line(0),
        csv_line(1, symbol="ETH/USDT"),
        csv_line(2, timeframe="1h"),
        csv_line(3, symbol="btc/usdt"),
    ]
    result = load_lines(tmp_path, lines, strict=False)
    codes = _codes(result.report.errors)
    assert IssueCode.SYMBOL_MISMATCH in codes
    assert IssueCode.TIMEFRAME_MISMATCH in codes
    assert [error.row_number for error in result.report.errors[:2]] == [3, 4]
    assert result.report.valid_rows == 2


# --------------------------------------------------------------------------- row validation


@pytest.mark.parametrize("value", ["abc", "1_000", "NaN", "Infinity", "", "1,5", "0x10", "--1"])
def test_invalid_decimals_are_rejected(tmp_path: Path, value: str) -> None:
    raw = f'"{value}"' if "," in value else value
    report = _strict_failure(tmp_path, [csv_line(0), csv_line(1, close=raw)])
    error = report.errors[0]
    assert error.code is IssueCode.INVALID_DECIMAL
    assert (error.row_number, error.column) == (3, "close")
    assert report.invalid_rows == 1
    assert report.valid_rows == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"high": "100.00", "low": "101.00"},
        {"open_": "0"},
        {"open_": "-1"},
        {"volume": "-0.1"},
        {"high": "50", "low": "49", "open_": "100", "close": "50"},
    ],
    ids=["high_below_low", "zero_price", "negative_price", "negative_volume", "open_above_high"],
)
def test_invalid_candles_are_rejected_by_domain_rules(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    report = _strict_failure(tmp_path, [csv_line(0, **overrides)])
    assert report.errors[0].code is IssueCode.INVALID_CANDLE
    assert report.errors[0].row_number == 2
    assert "Value error" not in report.errors[0].message


@pytest.mark.parametrize("value", ["yes", "", "2", "nope"])
def test_invalid_booleans_are_rejected(tmp_path: Path, value: str) -> None:
    report = _strict_failure(tmp_path, [csv_line(0, is_closed=value)])
    assert report.errors[0].code is IssueCode.INVALID_BOOLEAN


@pytest.mark.parametrize(
    "value",
    ["2026-01-15T12:00:00", "1768478400", "2026-01-15", "yesterday", ""],
    ids=["naive", "epoch", "date_only", "garbage", "empty"],
)
def test_invalid_or_naive_timestamps_are_rejected(tmp_path: Path, value: str) -> None:
    report = _strict_failure(tmp_path, [csv_line(0, open_time=value)])
    assert report.errors[0].code is IssueCode.INVALID_TIMESTAMP
    assert report.errors[0].column == "open_time"
    assert report.errors[0].raw_value == value


def test_close_time_must_match_timeframe(tmp_path: Path) -> None:
    line = csv_line(0, close_time=iso_z(BASE_OPEN + timedelta(minutes=4)))
    report = _strict_failure(tmp_path, [line])
    assert report.errors[0].code is IssueCode.INVALID_CANDLE


@pytest.mark.parametrize("line", ["a,b", csv_line(0) + ",extra"], ids=["short", "long"])
def test_corrupt_rows_are_reported_with_row_numbers(tmp_path: Path, line: str) -> None:
    report = _strict_failure(tmp_path, [csv_line(0), line])
    assert report.errors[0].code is IssueCode.CORRUPT_ROW
    assert report.errors[0].row_number == 3
    assert report.rows_read == 2


def test_long_raw_values_are_truncated_in_issues(tmp_path: Path) -> None:
    report = _strict_failure(tmp_path, [csv_line(0, close="x" * 200)])
    raw = report.errors[0].raw_value
    assert raw is not None
    assert raw.endswith("...")
    assert len(raw) <= 70


def test_oversized_csv_field_is_reported_as_parse_error(tmp_path: Path) -> None:
    result = load_lines(tmp_path, [csv_line(0), "a" * 200_000], strict=False)
    assert IssueCode.CSV_PARSE_ERROR in _codes(result.report.errors)
    assert result.report.valid_rows == 1


# --------------------------------------------------------------------------- sequence


def test_duplicates_reject_every_occurrence(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(1), csv_line(1, volume="99"), csv_line(2)]
    report = load_lines(tmp_path, lines, strict=False).report
    assert report.duplicate_count == 1
    assert report.invalid_rows == 2
    assert report.valid_rows == 2
    assert _codes(report.errors) == [IssueCode.DUPLICATE_CANDLE] * 2
    assert report.status is DataQualityStatus.INVALID
    assert report.gap_count == 1


def test_unsorted_rows_are_rejected_not_sorted(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(2), csv_line(1)]
    result = load_lines(tmp_path, lines, strict=False)
    assert result.report.errors[0].code is IssueCode.OUT_OF_ORDER
    assert result.report.errors[0].row_number == 4
    assert [candle.open_time for candle in result.candles] == [open_at(0), open_at(2)]


def test_misaligned_intervals_are_rejected(tmp_path: Path) -> None:
    shifted = csv_line(
        1,
        open_time=iso_z(BASE_OPEN + timedelta(minutes=7)),
        close_time=iso_z(BASE_OPEN + timedelta(minutes=12)),
    )
    report = _strict_failure(tmp_path, [csv_line(0), shifted])
    assert report.errors[0].code is IssueCode.MISALIGNED_INTERVAL
    assert report.errors[0].row_number == 3


def test_gaps_are_reported_never_filled(tmp_path: Path) -> None:
    result = load_lines(tmp_path, [csv_line(0), csv_line(1), csv_line(4), csv_line(6)])
    report = result.report
    assert len(result.candles) == 4
    assert report.status is DataQualityStatus.GAP_DETECTED
    assert (report.gap_count, report.missing_interval_count) == (2, 3)
    assert report.gaps[0].gap_start == open_at(2)
    assert report.gaps[0].gap_end == open_at(4)
    assert report.gaps[0].missing_count == 2
    assert report.warnings[0].code is IssueCode.MISSING_INTERVAL
    assert report.warnings[0].row_number == 4
    assert report.error_count == 0
    assert not result.is_clean


def test_gaps_can_be_configured_as_fatal(tmp_path: Path) -> None:
    report = _strict_failure(tmp_path, [csv_line(0), csv_line(2)], gaps_are_fatal=True)
    assert report.errors[0].code is IssueCode.MISSING_INTERVAL
    assert report.status is DataQualityStatus.INVALID


# --------------------------------------------------------------------------- incomplete


def _lines_with_incomplete_tail() -> list[str]:
    return [csv_line(0), csv_line(1), csv_line(2, is_closed="false")]


def test_incomplete_candles_are_rejected_by_default(tmp_path: Path) -> None:
    report = _strict_failure(tmp_path, _lines_with_incomplete_tail())
    assert report.errors[0].code is IssueCode.INCOMPLETE_CANDLE_REJECTED
    assert report.errors[0].row_number == 4
    assert report.valid_rows == 2


def test_keep_as_tail_policy_flags_the_dataset_incomplete(tmp_path: Path) -> None:
    result = load_lines(
        tmp_path,
        _lines_with_incomplete_tail(),
        incomplete_candle_policy=IncompleteCandlePolicy.KEEP_AS_TAIL,
    )
    report = result.report
    assert report.status is DataQualityStatus.INCOMPLETE
    assert (report.valid_rows, report.closed_candle_count, report.incomplete_candle_count) == (
        3,
        2,
        1,
    )
    assert report.warnings[0].code is IssueCode.INCOMPLETE_TAIL_KEPT
    assert result.candles[-1].is_closed is False


def test_keep_as_tail_rejects_non_tail_incomplete_candles(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(1, is_closed="false"), csv_line(2)]
    report = _strict_failure(
        tmp_path, lines, incomplete_candle_policy=IncompleteCandlePolicy.KEEP_AS_TAIL
    )
    assert report.errors[0].code is IssueCode.INCOMPLETE_NOT_TAIL
    assert report.errors[0].row_number == 3


def test_exclude_policy_counts_and_reports_excluded_rows(tmp_path: Path) -> None:
    result = load_lines(
        tmp_path,
        _lines_with_incomplete_tail(),
        incomplete_candle_policy=IncompleteCandlePolicy.EXCLUDE,
    )
    report = result.report
    assert (report.rows_read, report.valid_rows, report.excluded_rows) == (3, 2, 1)
    assert report.invalid_rows == 0
    assert report.warnings[0].code is IssueCode.INCOMPLETE_CANDLE_EXCLUDED
    assert report.status is DataQualityStatus.DEGRADED
    assert all(candle.is_closed for candle in result.candles)


# --------------------------------------------------------------------------- close time


def _inclusive_line(index: int) -> str:
    last_ms = open_at(index) + STEP - timedelta(milliseconds=1)
    return csv_line(index, close_time=iso_z(last_ms))


def test_inclusive_close_time_semantics_add_exactly_one_millisecond(tmp_path: Path) -> None:
    result = load_lines(
        tmp_path,
        [_inclusive_line(0), _inclusive_line(1)],
        close_time_semantics="INCLUSIVE_LAST_MILLISECOND",
    )
    assert result.candles[0].close_time == open_at(1)
    assert result.report.status is DataQualityStatus.OK


def test_exclusive_semantics_reject_inclusive_timestamps(tmp_path: Path) -> None:
    report = _strict_failure(tmp_path, [_inclusive_line(0)])
    assert report.errors[0].code is IssueCode.INVALID_CANDLE


def test_inclusive_semantics_reject_exclusive_timestamps(tmp_path: Path) -> None:
    report = _strict_failure(
        tmp_path, [csv_line(0)], close_time_semantics="INCLUSIVE_LAST_MILLISECOND"
    )
    assert report.errors[0].code is IssueCode.INVALID_CANDLE


# --------------------------------------------------------------------------- modes / caps


def test_diagnostic_mode_returns_valid_rows_with_invalid_report(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(1, close="oops"), csv_line(2)]
    result = load_lines(tmp_path, lines, strict=False)
    assert result.report.status is DataQualityStatus.INVALID
    assert not result.is_clean
    assert len(result.candles) == 2
    assert result.report.error_count == 1


def test_issue_cap_keeps_counts_exact_and_flags_truncation(tmp_path: Path) -> None:
    lines = [csv_line(index, close="bad") for index in range(5)]
    report = load_lines(tmp_path, lines, strict=False, max_reported_issues=2).report
    assert len(report.errors) == 2
    assert report.error_count == 6  # five bad rows plus EMPTY_DATASET
    assert report.invalid_rows == 5
    assert report.issues_truncated is True


def test_strict_error_message_names_first_problem(tmp_path: Path) -> None:
    with pytest.raises(DatasetValidationError, match=r"INVALID_DECIMAL.*row 2"):
        load_lines(tmp_path, [csv_line(0, close="x")])


def test_report_issues_serialize_with_severity(tmp_path: Path) -> None:
    result = load_lines(tmp_path, [csv_line(0), csv_line(2)])
    assert result.report.warnings[0].severity is IssueSeverity.WARNING
    assert result.report.errors == ()


def test_load_result_requires_matching_candle_count(tmp_path: Path) -> None:
    result = load_lines(tmp_path, clean_lines(2))
    with pytest.raises(ValidationError, match="valid_rows"):
        DatasetLoadResult(candles=result.candles[:1], report=result.report)
