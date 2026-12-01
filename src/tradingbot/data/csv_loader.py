"""Deterministic, exchange-independent historical OHLCV CSV loader with explicit validation.

Nothing is silently repaired, sorted, merged, interpolated, or discarded: every rejected or
excluded row is reported with its source file and row number.
"""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final, Self, assert_never

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from tradingbot.data.config import (
    CloseTimeSemantics,
    HistoricalDatasetConfig,
    IncompleteCandlePolicy,
    summarize_validation_error,
)
from tradingbot.data.exceptions import DatasetFileError, DatasetValidationError
from tradingbot.data.quality import (
    COSMETIC_WARNING_CODES,
    DataGap,
    DataQualityReport,
    IssueCode,
    IssueSeverity,
    ValidationIssue,
    derive_quality_status,
)
from tradingbot.data.validation import ParsedRow, check_sequence, find_gaps
from tradingbot.domain import (
    Candle,
    DecimalBoundsError,
    DecimalLimits,
    parse_exact_decimal,
    parse_utc_datetime,
)
from tradingbot.logging import get_logger

_LOG = get_logger("data.csv_loader")

_DECIMAL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$", re.ASCII
)
_TRUE_VALUES: Final[frozenset[str]] = frozenset({"true", "1"})
_FALSE_VALUES: Final[frozenset[str]] = frozenset({"false", "0"})
_MAX_RAW_VALUE_CHARS: Final[int] = 64
_ENCODING: Final[str] = "utf-8-sig"


class DatasetLoadResult(BaseModel):
    """Loaded candles (ascending by `open_time`) together with their quality report."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candles: tuple[Candle, ...]
    report: DataQualityReport

    @model_validator(mode="after")
    def _validate_result(self) -> Self:
        if len(self.candles) != self.report.valid_rows:
            raise ValueError("candle count must equal report.valid_rows.")
        return self

    @property
    def is_clean(self) -> bool:
        """True only when the whole dataset is OK with zero errors."""
        return self.report.is_clean


class _IssueCollector:
    """Collects issues with exact counts and a deterministic cap on listed issues."""

    def __init__(self, source_file: str, limit: int) -> None:
        self._source_file = source_file
        self._limit = limit
        self.errors: list[ValidationIssue] = []
        self.warnings: list[ValidationIssue] = []
        self.error_count = 0
        self.warning_count = 0
        self.degrading_warning_count = 0

    def add(self, issue: ValidationIssue) -> None:
        if issue.severity is IssueSeverity.ERROR:
            self.error_count += 1
            if len(self.errors) < self._limit:
                self.errors.append(issue)
            return
        self.warning_count += 1
        if issue.code not in COSMETIC_WARNING_CODES:
            self.degrading_warning_count += 1
        if len(self.warnings) < self._limit:
            self.warnings.append(issue)

    def report(
        self,
        severity: IssueSeverity,
        code: IssueCode,
        message: str,
        *,
        row_number: int | None = None,
        column: str | None = None,
        raw_value: str | None = None,
    ) -> None:
        shown = raw_value
        if shown is not None and len(shown) > _MAX_RAW_VALUE_CHARS:
            shown = shown[:_MAX_RAW_VALUE_CHARS] + "..."
        self.add(
            ValidationIssue(
                severity=severity,
                code=code,
                message=message,
                source_file=self._source_file,
                row_number=row_number,
                column=column,
                raw_value=shown,
            )
        )

    def error(
        self,
        code: IssueCode,
        message: str,
        *,
        row_number: int | None = None,
        column: str | None = None,
        raw_value: str | None = None,
    ) -> None:
        self.report(
            IssueSeverity.ERROR,
            code,
            message,
            row_number=row_number,
            column=column,
            raw_value=raw_value,
        )

    def warning(
        self,
        code: IssueCode,
        message: str,
        *,
        row_number: int | None = None,
        column: str | None = None,
        raw_value: str | None = None,
    ) -> None:
        self.report(
            IssueSeverity.WARNING,
            code,
            message,
            row_number=row_number,
            column=column,
            raw_value=raw_value,
        )


@dataclass(frozen=True, slots=True)
class _Columns:
    required: dict[str, int]
    symbol: int | None
    timeframe: int | None
    width: int


@dataclass(slots=True)
class _ScanResult:
    header_ok: bool = False
    rows_read: int = 0
    parsed: list[ParsedRow] = field(default_factory=list)
    invalid_rows: set[int] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class _Outcome:
    kept: tuple[ParsedRow, ...]
    invalid_rows: frozenset[int]
    excluded_rows: int
    duplicate_count: int


def _read_file_bytes(path: Path) -> bytes:
    if not path.is_file():
        raise DatasetFileError(f"Dataset file not found or not a regular file: {path}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DatasetFileError(f"Dataset file could not be read: {path}: {exc}") from exc


def _decode(raw: bytes, path: Path) -> str:
    try:
        return raw.decode(_ENCODING)
    except UnicodeDecodeError as exc:
        raise DatasetFileError(f"Dataset file {path} is not valid UTF-8: {exc}") from exc


def _resolve_header(
    header_row: list[str],
    line: int,
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
) -> _Columns | None:
    names = [name.strip() for name in header_row]
    schema = config.csv_schema
    required = schema.required_columns()
    optional = schema.optional_columns()
    mapped_names = {*required.values(), *optional.values()}

    failed = False
    for duplicate in sorted({name for name in names if names.count(name) > 1}):
        collector.error(
            IssueCode.DUPLICATE_COLUMN,
            f"Header column {duplicate!r} appears more than once.",
            row_number=line,
            column=duplicate,
        )
        failed = True

    required_index: dict[str, int] = {}
    for canonical, header_name in required.items():
        if header_name not in names:
            collector.error(
                IssueCode.MISSING_COLUMN,
                f"Required column {header_name!r} (field '{canonical}') is missing.",
                row_number=line,
                column=header_name,
            )
            failed = True
        else:
            required_index[canonical] = names.index(header_name)

    for name in names:
        if name not in mapped_names:
            collector.warning(
                IssueCode.UNKNOWN_COLUMN,
                f"Unknown column {name!r} is ignored.",
                row_number=line,
                column=name,
            )

    if failed:
        return None
    symbol_name = optional.get("symbol")
    timeframe_name = optional.get("timeframe")
    return _Columns(
        required=required_index,
        symbol=names.index(symbol_name) if symbol_name in names else None,
        timeframe=names.index(timeframe_name) if timeframe_name in names else None,
        width=len(names),
    )


def _parse_timestamp(
    raw: str, column: str, line: int, collector: _IssueCollector
) -> datetime | None:
    try:
        return parse_utc_datetime(raw)
    except ValueError as exc:
        collector.error(
            IssueCode.INVALID_TIMESTAMP,
            f"Invalid timestamp in '{column}': {exc}",
            row_number=line,
            column=column,
            raw_value=raw,
        )
        return None


def _parse_decimal(
    raw: str,
    column: str,
    line: int,
    collector: _IssueCollector,
    limits: DecimalLimits,
) -> Decimal | None:
    if not _DECIMAL_RE.match(raw):
        collector.error(
            IssueCode.INVALID_DECIMAL,
            f"'{column}' is not a plain decimal number.",
            row_number=line,
            column=column,
            raw_value=raw,
        )
        return None
    try:
        return parse_exact_decimal(raw, limits)
    except DecimalBoundsError as exc:
        collector.error(
            IssueCode.DECIMAL_OUT_OF_BOUNDS,
            f"'{column}' is outside the configured numeric bounds: {exc}",
            row_number=line,
            column=column,
            raw_value=raw,
        )
        return None
    except ValueError as exc:
        collector.error(
            IssueCode.INVALID_DECIMAL,
            f"Invalid decimal in '{column}': {exc}",
            row_number=line,
            column=column,
            raw_value=raw,
        )
        return None


def _parse_bool(raw: str, column: str, line: int, collector: _IssueCollector) -> bool | None:
    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    collector.error(
        IssueCode.INVALID_BOOLEAN,
        f"'{column}' must be one of true/false/1/0.",
        row_number=line,
        column=column,
        raw_value=raw,
    )
    return None


def _check_label_columns(
    row: list[str],
    line: int,
    columns: _Columns,
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
) -> None:
    schema = config.csv_schema
    if columns.symbol is not None and schema.symbol is not None:
        raw_symbol = row[columns.symbol].strip()
        if raw_symbol.upper() != config.symbol:
            collector.error(
                IssueCode.SYMBOL_MISMATCH,
                f"Row symbol does not match dataset symbol {config.symbol!r}.",
                row_number=line,
                column=schema.symbol,
                raw_value=raw_symbol,
            )
    if columns.timeframe is not None and schema.timeframe is not None:
        raw_timeframe = row[columns.timeframe].strip()
        if raw_timeframe != config.timeframe.value:
            collector.error(
                IssueCode.TIMEFRAME_MISMATCH,
                f"Row timeframe does not match dataset timeframe {config.timeframe.value!r}.",
                row_number=line,
                column=schema.timeframe,
                raw_value=raw_timeframe,
            )


def _adjust_close_time(close_time: datetime, semantics: CloseTimeSemantics) -> datetime:
    match semantics:
        case CloseTimeSemantics.EXCLUSIVE:
            return close_time
        case CloseTimeSemantics.INCLUSIVE_LAST_MILLISECOND:
            return close_time + timedelta(milliseconds=1)
        case _ as unreachable:
            assert_never(unreachable)


def _parse_candle(
    row: list[str],
    line: int,
    columns: _Columns,
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
) -> Candle | None:
    headers = config.csv_schema.required_columns()
    raw = {name: row[index].strip() for name, index in columns.required.items()}
    errors_before = collector.error_count

    _check_label_columns(row, line, columns, config, collector)
    open_time = _parse_timestamp(raw["open_time"], headers["open_time"], line, collector)
    close_time = _parse_timestamp(raw["close_time"], headers["close_time"], line, collector)
    price_limits = config.price_limits
    open_price = _parse_decimal(raw["open"], headers["open"], line, collector, price_limits)
    high_price = _parse_decimal(raw["high"], headers["high"], line, collector, price_limits)
    low_price = _parse_decimal(raw["low"], headers["low"], line, collector, price_limits)
    close_price = _parse_decimal(raw["close"], headers["close"], line, collector, price_limits)
    volume = _parse_decimal(raw["volume"], headers["volume"], line, collector, config.volume_limits)
    is_closed = _parse_bool(raw["is_closed"], headers["is_closed"], line, collector)

    if (
        collector.error_count > errors_before
        or open_time is None
        or close_time is None
        or open_price is None
        or high_price is None
        or low_price is None
        or close_price is None
        or volume is None
        or is_closed is None
    ):
        return None

    try:
        return Candle(
            symbol=config.symbol,
            timeframe=config.timeframe,
            open_time=open_time,
            close_time=_adjust_close_time(close_time, config.close_time_semantics),
            open=open_price,
            high=high_price,
            low=low_price,
            close=close_price,
            volume=volume,
            is_closed=is_closed,
            exchange=config.exchange,
            source=config.source,
            source_type=config.source_type,
        )
    except ValidationError as exc:
        collector.error(
            IssueCode.INVALID_CANDLE,
            summarize_validation_error(exc),
            row_number=line,
        )
        return None


def _handle_data_row(
    row: list[str],
    line: int,
    columns: _Columns,
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
    result: _ScanResult,
) -> None:
    result.rows_read += 1
    if len(row) != columns.width:
        collector.error(
            IssueCode.CORRUPT_ROW,
            f"Expected {columns.width} fields but found {len(row)}.",
            row_number=line,
        )
        result.invalid_rows.add(line)
        return
    candle = _parse_candle(row, line, columns, config, collector)
    if candle is None:
        result.invalid_rows.add(line)
    else:
        result.parsed.append(ParsedRow(row_number=line, candle=candle))


def _scan_rows(
    text: str,
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
) -> _ScanResult:
    result = _ScanResult()
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header_row: list[str] | None = None
        header_line = 0
        for row in reader:
            if not row:
                collector.warning(
                    IssueCode.BLANK_LINE, "Blank line ignored.", row_number=reader.line_num
                )
                continue
            header_row = row
            header_line = reader.line_num
            break
        if header_row is None:
            collector.error(IssueCode.EMPTY_FILE, "File contains no header row.")
            return result
        columns = _resolve_header(header_row, header_line, config, collector)
        if columns is None:
            return result
        result.header_ok = True
        for row in reader:
            line = reader.line_num
            if not row:
                collector.warning(IssueCode.BLANK_LINE, "Blank line ignored.", row_number=line)
                continue
            _handle_data_row(row, line, columns, config, collector, result)
    except csv.Error as exc:
        collector.error(
            IssueCode.CSV_PARSE_ERROR,
            f"CSV parsing stopped: {exc}",
            row_number=max(reader.line_num, 1),
        )
    return result


def _apply_sequence_and_policy(
    scan: _ScanResult,
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
    source_file: str,
) -> _Outcome:
    sequence = check_sequence(scan.parsed, source_file=source_file)
    for issue in sequence.issues:
        collector.add(issue)
    invalid = set(scan.invalid_rows) | set(sequence.rejected_rows)
    kept = list(sequence.kept)
    excluded = 0
    flag_column = config.csv_schema.is_closed

    incomplete = [row for row in kept if not row.candle.is_closed]
    if incomplete:
        match config.incomplete_candle_policy:
            case IncompleteCandlePolicy.REJECT:
                for row in incomplete:
                    collector.error(
                        IssueCode.INCOMPLETE_CANDLE_REJECTED,
                        "Incomplete candle (is_closed=false) rejected by policy REJECT.",
                        row_number=row.row_number,
                        column=flag_column,
                    )
                    invalid.add(row.row_number)
                kept = [row for row in kept if row.candle.is_closed]
            case IncompleteCandlePolicy.KEEP_AS_TAIL:
                tail = kept[-1]
                for row in incomplete:
                    if row is tail:
                        collector.warning(
                            IssueCode.INCOMPLETE_TAIL_KEPT,
                            "Incomplete final candle kept and flagged; it is not a completed bar.",
                            row_number=row.row_number,
                            column=flag_column,
                        )
                    else:
                        collector.error(
                            IssueCode.INCOMPLETE_NOT_TAIL,
                            "Incomplete candle is not the final candle and cannot be kept.",
                            row_number=row.row_number,
                            column=flag_column,
                        )
                        invalid.add(row.row_number)
                kept = [row for row in kept if row.candle.is_closed or row is tail]
            case IncompleteCandlePolicy.EXCLUDE:
                for row in incomplete:
                    collector.warning(
                        IssueCode.INCOMPLETE_CANDLE_EXCLUDED,
                        "Incomplete candle excluded explicitly by policy EXCLUDE.",
                        row_number=row.row_number,
                        column=flag_column,
                    )
                excluded = len(incomplete)
                kept = [row for row in kept if row.candle.is_closed]
            case _ as unreachable:
                assert_never(unreachable)

    return _Outcome(
        kept=tuple(kept),
        invalid_rows=frozenset(invalid),
        excluded_rows=excluded,
        duplicate_count=sequence.duplicate_count,
    )


def _report_gaps(
    gaps: tuple[DataGap, ...],
    kept: tuple[ParsedRow, ...],
    config: HistoricalDatasetConfig,
    collector: _IssueCollector,
) -> None:
    row_by_open = {row.candle.open_time: row.row_number for row in kept}
    severity = IssueSeverity.ERROR if config.gaps_are_fatal else IssueSeverity.WARNING
    for gap in gaps:
        collector.report(
            severity,
            IssueCode.MISSING_INTERVAL,
            f"{gap.missing_count} missing candle interval(s) between "
            f"{gap.gap_start.isoformat()} and {gap.gap_end.isoformat()}; nothing was synthesized.",
            row_number=row_by_open[gap.gap_end],
            column=config.csv_schema.open_time,
        )


def _issue_order(issue: ValidationIssue) -> tuple[bool, int]:
    """Order issues by row number (stable); file-level issues without a row come last."""
    return (issue.row_number is None, issue.row_number or 0)


def load_historical_csv(config: HistoricalDatasetConfig) -> DatasetLoadResult:
    """Load and validate one historical OHLCV CSV dataset.

    Raises:
        DatasetFileError: the file is missing, unreadable, or not valid UTF-8.
        DatasetValidationError: `config.strict` is true and any fatal error was found; the
            full `DataQualityReport` is attached to the exception.

    With `config.strict=False` (diagnostic mode) the valid rows and an `INVALID` report are
    returned instead; such a result is never treated as decision-ready by the store.
    """
    source_file = config.path.name
    raw_bytes = _read_file_bytes(config.path)
    text = _decode(raw_bytes, config.path)
    collector = _IssueCollector(source_file, config.max_reported_issues)

    scan = _scan_rows(text, config, collector)
    outcome = _apply_sequence_and_policy(scan, config, collector, source_file)
    candles = tuple(row.candle for row in outcome.kept)
    gaps = find_gaps(candles)
    _report_gaps(gaps, outcome.kept, config, collector)
    if scan.header_ok and not candles:
        collector.error(IssueCode.EMPTY_DATASET, "Dataset contains no valid candles.")

    closed_count = sum(1 for candle in candles if candle.is_closed)
    incomplete_count = len(candles) - closed_count
    report = DataQualityReport(
        source_file=source_file,
        file_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        symbol=config.symbol,
        timeframe=config.timeframe,
        rows_read=scan.rows_read,
        valid_rows=len(candles),
        invalid_rows=len(outcome.invalid_rows),
        excluded_rows=outcome.excluded_rows,
        duplicate_count=outcome.duplicate_count,
        gap_count=len(gaps),
        missing_interval_count=sum(gap.missing_count for gap in gaps),
        first_candle_time=candles[0].open_time if candles else None,
        last_candle_time=candles[-1].open_time if candles else None,
        closed_candle_count=closed_count,
        incomplete_candle_count=incomplete_count,
        errors=tuple(sorted(collector.errors, key=_issue_order)),
        warnings=tuple(sorted(collector.warnings, key=_issue_order)),
        error_count=collector.error_count,
        warning_count=collector.warning_count,
        issues_truncated=(
            collector.error_count > len(collector.errors)
            or collector.warning_count > len(collector.warnings)
        ),
        gaps=gaps[: config.max_reported_issues],
        status=derive_quality_status(
            error_count=collector.error_count,
            has_incomplete_candle=incomplete_count > 0,
            gap_count=len(gaps),
            degrading_warning_count=collector.degrading_warning_count,
        ),
    )

    summary = {
        "dataset_file": source_file,
        "dataset_symbol": report.symbol,
        "dataset_timeframe": report.timeframe.value,
        "rows_read": report.rows_read,
        "valid_rows": report.valid_rows,
        "invalid_rows": report.invalid_rows,
        "dataset_status": report.status.value,
    }
    if report.error_count or report.warning_count:
        _LOG.warning("Historical dataset loaded with issues", extra=summary)
    else:
        _LOG.info("Historical dataset loaded", extra=summary)

    if report.error_count > 0 and config.strict:
        first = report.errors[0]
        location = f" (row {first.row_number})" if first.row_number is not None else ""
        raise DatasetValidationError(
            f"Dataset {source_file} failed validation with {report.error_count} error(s); "
            f"first: [{first.code.value}]{location} {first.message}",
            report,
        )
    return DatasetLoadResult(candles=candles, report=report)
