"""Stage 2 sequence validation, gap detection, and quality report invariant tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.data import (
    DataGap,
    DataQualityReport,
    DatasetValidationError,
    IssueCode,
    IssueSeverity,
    MarketDataError,
    ValidationIssue,
)
from tradingbot.data.exceptions import (
    CandleConflictError,
    DatasetConfigError,
    DatasetFileError,
    DuplicateDatasetError,
    InsufficientHistoryError,
    ReadOnlySeriesError,
    UnknownDatasetError,
)
from tradingbot.data.quality import COSMETIC_WARNING_CODES, derive_quality_status
from tradingbot.data.validation import (
    ParsedRow,
    check_sequence,
    find_gaps,
    timedelta_to_decimal_seconds,
)
from tradingbot.domain import Candle, DataQualityStatus, DataSourceType, Timeframe
from unit.data_support import BASE_OPEN, NAIVE_TIME, open_at


def make_candle(open_time: datetime, *, timeframe: Timeframe = Timeframe.M5) -> Candle:
    return Candle(
        symbol="BTC/USDT",
        timeframe=timeframe,
        open_time=open_time,
        close_time=open_time + timeframe.duration,
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100.5"),
        volume=Decimal(1),
        is_closed=True,
        source_type=DataSourceType.SYNTHETIC,
    )


def rows(*offsets_minutes: int) -> list[ParsedRow]:
    return [
        ParsedRow(row_number=index + 2, candle=make_candle(BASE_OPEN + timedelta(minutes=offset)))
        for index, offset in enumerate(offsets_minutes)
    ]


# --------------------------------------------------------------------------- helpers


def test_timedelta_to_decimal_seconds_is_exact() -> None:
    assert timedelta_to_decimal_seconds(timedelta(seconds=1, microseconds=1)) == Decimal("1.000001")
    assert timedelta_to_decimal_seconds(timedelta(days=1)) == Decimal(86_400)
    assert timedelta_to_decimal_seconds(timedelta(0)) == Decimal(0)


def test_find_gaps_counts_missing_intervals() -> None:
    candles = [make_candle(open_at(index)) for index in (0, 1, 4, 5, 9)]
    gaps = find_gaps(candles)
    assert [gap.missing_count for gap in gaps] == [2, 3]
    assert gaps[0].gap_start == open_at(2)
    assert gaps[0].gap_end == open_at(4)


def test_find_gaps_returns_nothing_for_contiguous_or_tiny_series() -> None:
    assert find_gaps([]) == ()
    assert find_gaps([make_candle(BASE_OPEN)]) == ()
    assert find_gaps([make_candle(open_at(index)) for index in range(4)]) == ()


def test_find_gaps_rounds_partial_steps_up() -> None:
    candles = [make_candle(BASE_OPEN), make_candle(BASE_OPEN + timedelta(minutes=7))]
    assert find_gaps(candles)[0].missing_count == 1


def test_check_sequence_accepts_clean_rows() -> None:
    result = check_sequence(rows(0, 5, 10), source_file="f.csv")
    assert len(result.kept) == 3
    assert result.issues == ()
    assert result.duplicate_count == 0


def test_check_sequence_rejects_all_duplicate_occurrences() -> None:
    result = check_sequence(rows(0, 5, 5, 5, 10), source_file="f.csv")
    assert [row.row_number for row in result.kept] == [2, 6]
    assert result.rejected_rows == frozenset({3, 4, 5})
    assert result.duplicate_count == 2
    assert {issue.code for issue in result.issues} == {IssueCode.DUPLICATE_CANDLE}


def test_check_sequence_long_duplicate_lists_are_abbreviated() -> None:
    result = check_sequence(rows(*([5] * 15)), source_file="f.csv")
    assert "15 rows" in result.issues[0].message
    assert result.duplicate_count == 14


def test_check_sequence_flags_out_of_order_and_misaligned_rows() -> None:
    result = check_sequence(rows(0, 10, 5, 12, 15), source_file="f.csv")
    codes = {issue.row_number: issue.code for issue in result.issues}
    assert codes == {4: IssueCode.OUT_OF_ORDER, 5: IssueCode.MISALIGNED_INTERVAL}
    assert [row.row_number for row in result.kept] == [2, 3, 6]


def test_check_sequence_does_not_mutate_input() -> None:
    original = rows(0, 10, 5)
    snapshot = list(original)
    check_sequence(original, source_file="f.csv")
    assert original == snapshot


# --------------------------------------------------------------------------- status


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (
            {"error_count": 1, "has_incomplete_candle": True, "gap_count": 1, "degrading": 1},
            DataQualityStatus.INVALID,
        ),
        (
            {"error_count": 0, "has_incomplete_candle": True, "gap_count": 1, "degrading": 1},
            DataQualityStatus.INCOMPLETE,
        ),
        (
            {"error_count": 0, "has_incomplete_candle": False, "gap_count": 1, "degrading": 1},
            DataQualityStatus.GAP_DETECTED,
        ),
        (
            {"error_count": 0, "has_incomplete_candle": False, "gap_count": 0, "degrading": 1},
            DataQualityStatus.DEGRADED,
        ),
        (
            {"error_count": 0, "has_incomplete_candle": False, "gap_count": 0, "degrading": 0},
            DataQualityStatus.OK,
        ),
    ],
)
def test_status_precedence(kwargs: dict[str, Any], expected: DataQualityStatus) -> None:
    assert (
        derive_quality_status(
            error_count=kwargs["error_count"],
            has_incomplete_candle=kwargs["has_incomplete_candle"],
            gap_count=kwargs["gap_count"],
            degrading_warning_count=kwargs["degrading"],
        )
        is expected
    )


def test_cosmetic_warning_codes_are_limited() -> None:
    assert {IssueCode.BLANK_LINE, IssueCode.UNKNOWN_COLUMN} == COSMETIC_WARNING_CODES


# --------------------------------------------------------------------------- report model


def _issue(severity: IssueSeverity) -> ValidationIssue:
    return ValidationIssue(
        severity=severity,
        code=IssueCode.CORRUPT_ROW,
        message="m",
        source_file="f.csv",
        row_number=2,
    )


def report_kwargs(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "source_file": "f.csv",
        "file_sha256": "0" * 64,
        "symbol": "BTC/USDT",
        "timeframe": Timeframe.M5,
        "rows_read": 2,
        "valid_rows": 2,
        "invalid_rows": 0,
        "first_candle_time": open_at(0),
        "last_candle_time": open_at(1),
        "closed_candle_count": 2,
        "status": DataQualityStatus.OK,
    }
    values.update(overrides)
    return values


def test_valid_report_is_clean_and_immutable() -> None:
    report = DataQualityReport(**report_kwargs())
    assert report.is_clean
    with pytest.raises(ValidationError):
        report.rows_read = 5  # type: ignore[misc]


def test_degraded_report_is_not_clean() -> None:
    report = DataQualityReport(**report_kwargs(status=DataQualityStatus.DEGRADED))
    assert not report.is_clean


@pytest.mark.parametrize(
    "overrides",
    [
        {"rows_read": 3},
        {"closed_candle_count": 1},
        {"errors": (_issue(IssueSeverity.WARNING),), "error_count": 1},
        {"warnings": (_issue(IssueSeverity.ERROR),), "warning_count": 1},
        {"errors": (_issue(IssueSeverity.ERROR),), "error_count": 0},
        {"warnings": (_issue(IssueSeverity.WARNING),), "warning_count": 0},
        {"error_count": 3, "issues_truncated": False, "status": DataQualityStatus.INVALID},
        {"issues_truncated": True},
        {"status": DataQualityStatus.INVALID},
        {"error_count": 1, "status": DataQualityStatus.OK},
        {"gap_count": 1},
        {"incomplete_candle_count": 1, "closed_candle_count": 1},
        {"first_candle_time": None},
        {"first_candle_time": None, "last_candle_time": None},
        {"first_candle_time": open_at(5)},
        {"duplicate_count": 1},
        {"gaps": (DataGap(gap_start=open_at(2), gap_end=open_at(3), missing_count=1),)},
    ],
    ids=[
        "rows_mismatch",
        "closed_incomplete_mismatch",
        "warning_in_errors",
        "error_in_warnings",
        "error_count_low",
        "warning_count_low",
        "truncation_not_flagged",
        "truncation_flag_without_cap",
        "invalid_without_errors",
        "errors_but_ok",
        "ok_with_gap",
        "ok_with_incomplete",
        "one_timestamp_missing",
        "timestamps_with_rows",
        "first_after_last",
        "duplicates_exceed_invalid",
        "gaps_exceed_count",
    ],
)
def test_report_invariants_are_enforced(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DataQualityReport(**report_kwargs(**overrides))


def test_empty_report_requires_no_candle_timestamps() -> None:
    report = DataQualityReport(
        **report_kwargs(
            rows_read=0,
            valid_rows=0,
            closed_candle_count=0,
            first_candle_time=None,
            last_candle_time=None,
            error_count=1,
            errors=(_issue(IssueSeverity.ERROR),),
            status=DataQualityStatus.INVALID,
        )
    )
    assert not report.is_clean


def test_validation_issue_rejects_row_zero_and_naive_gap_times() -> None:
    with pytest.raises(ValidationError):
        ValidationIssue(
            severity=IssueSeverity.ERROR,
            code=IssueCode.CORRUPT_ROW,
            message="m",
            source_file="f.csv",
            row_number=0,
        )
    with pytest.raises(ValidationError):
        DataGap(
            gap_start=NAIVE_TIME,
            gap_end=datetime(2026, 1, 2, tzinfo=UTC),
            missing_count=1,
        )


def test_exception_hierarchy_and_report_attachment() -> None:
    report = DataQualityReport(**report_kwargs())
    error = DatasetValidationError("boom", report)
    assert error.report is report
    for exc_type in (
        CandleConflictError,
        DatasetConfigError,
        DatasetFileError,
        DuplicateDatasetError,
        InsufficientHistoryError,
        ReadOnlySeriesError,
        UnknownDatasetError,
        DatasetValidationError,
    ):
        assert issubclass(exc_type, MarketDataError)
