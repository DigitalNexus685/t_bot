"""Structured validation issues and dataset quality reporting for historical market data."""

from enum import StrEnum
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.domain import DataQualityStatus, Symbol, Timeframe, UtcDatetime


class IssueSeverity(StrEnum):
    """Fatal errors invalidate a dataset; warnings are reported but non-fatal."""

    ERROR = "ERROR"
    WARNING = "WARNING"


class IssueCode(StrEnum):
    """Machine-readable validation issue identifiers."""

    EMPTY_FILE = "EMPTY_FILE"
    EMPTY_DATASET = "EMPTY_DATASET"
    MISSING_COLUMN = "MISSING_COLUMN"
    DUPLICATE_COLUMN = "DUPLICATE_COLUMN"
    UNKNOWN_COLUMN = "UNKNOWN_COLUMN"
    BLANK_LINE = "BLANK_LINE"
    CSV_PARSE_ERROR = "CSV_PARSE_ERROR"
    CORRUPT_ROW = "CORRUPT_ROW"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"
    INVALID_DECIMAL = "INVALID_DECIMAL"
    DECIMAL_OUT_OF_BOUNDS = "DECIMAL_OUT_OF_BOUNDS"
    INVALID_BOOLEAN = "INVALID_BOOLEAN"
    INVALID_CANDLE = "INVALID_CANDLE"
    SYMBOL_MISMATCH = "SYMBOL_MISMATCH"
    TIMEFRAME_MISMATCH = "TIMEFRAME_MISMATCH"
    DUPLICATE_CANDLE = "DUPLICATE_CANDLE"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    MISALIGNED_INTERVAL = "MISALIGNED_INTERVAL"
    MISSING_INTERVAL = "MISSING_INTERVAL"
    INCOMPLETE_CANDLE_REJECTED = "INCOMPLETE_CANDLE_REJECTED"
    INCOMPLETE_NOT_TAIL = "INCOMPLETE_NOT_TAIL"
    INCOMPLETE_TAIL_KEPT = "INCOMPLETE_TAIL_KEPT"
    INCOMPLETE_CANDLE_EXCLUDED = "INCOMPLETE_CANDLE_EXCLUDED"


COSMETIC_WARNING_CODES: Final[frozenset[IssueCode]] = frozenset(
    {IssueCode.BLANK_LINE, IssueCode.UNKNOWN_COLUMN}
)
"""Warnings that never affect data content and therefore never downgrade dataset status."""


class ValidationIssue(BaseModel):
    """A single traceable validation finding.

    `row_number` is the physical file line (header is line 1). For quoted multi-line CSV
    records it is the line on which the record ends.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    severity: IssueSeverity
    code: IssueCode
    message: str
    source_file: str
    row_number: int | None = Field(default=None, ge=1)
    column: str | None = None
    raw_value: str | None = None


class DataGap(BaseModel):
    """A run of missing candle intervals between two consecutive real candles.

    `gap_start` is the close_time of the candle before the gap and `gap_end` is the
    open_time of the candle after it. Missing candles are never synthesized.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    gap_start: UtcDatetime
    gap_end: UtcDatetime
    missing_count: int = Field(ge=1)


def derive_quality_status(
    *,
    error_count: int,
    has_incomplete_candle: bool,
    gap_count: int,
    degrading_warning_count: int,
) -> DataQualityStatus:
    """Derive dataset status. Precedence: INVALID > INCOMPLETE > GAP_DETECTED > DEGRADED > OK."""
    if error_count > 0:
        return DataQualityStatus.INVALID
    if has_incomplete_candle:
        return DataQualityStatus.INCOMPLETE
    if gap_count > 0:
        return DataQualityStatus.GAP_DETECTED
    if degrading_warning_count > 0:
        return DataQualityStatus.DEGRADED
    return DataQualityStatus.OK


class DataQualityReport(BaseModel):
    """Structured, JSON-serializable quality report for one loaded historical dataset.

    Row accounting invariant: `rows_read == valid_rows + invalid_rows + excluded_rows`.
    - `valid_rows`: rows present in the loaded candle series.
    - `invalid_rows`: rows rejected because of at least one error.
    - `excluded_rows`: rows excluded by an explicit, reported policy (incomplete candles).
    Blank lines are never counted as rows.

    `first_candle_time` and `last_candle_time` are `open_time` values of the first and last
    loaded candles. `duplicate_count` is the number of surplus rows (occurrences beyond the
    first); every occurrence of a duplicated timestamp is rejected.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_file: str
    file_sha256: str
    symbol: Symbol
    timeframe: Timeframe
    rows_read: int = Field(ge=0)
    valid_rows: int = Field(ge=0)
    invalid_rows: int = Field(ge=0)
    excluded_rows: int = Field(default=0, ge=0)
    duplicate_count: int = Field(default=0, ge=0)
    gap_count: int = Field(default=0, ge=0)
    missing_interval_count: int = Field(default=0, ge=0)
    first_candle_time: UtcDatetime | None = None
    last_candle_time: UtcDatetime | None = None
    closed_candle_count: int = Field(default=0, ge=0)
    incomplete_candle_count: int = Field(default=0, ge=0)
    errors: tuple[ValidationIssue, ...] = ()
    warnings: tuple[ValidationIssue, ...] = ()
    error_count: int = Field(default=0, ge=0)
    warning_count: int = Field(default=0, ge=0)
    issues_truncated: bool = False
    gaps: tuple[DataGap, ...] = ()
    status: DataQualityStatus

    @model_validator(mode="after")
    def _validate_report_consistency(self) -> Self:
        if self.rows_read != self.valid_rows + self.invalid_rows + self.excluded_rows:
            raise ValueError(
                "rows_read must equal valid_rows + invalid_rows + excluded_rows "
                f"({self.rows_read} != {self.valid_rows} + {self.invalid_rows} "
                f"+ {self.excluded_rows})."
            )
        if self.closed_candle_count + self.incomplete_candle_count != self.valid_rows:
            raise ValueError("closed + incomplete candle counts must equal valid_rows.")
        if any(issue.severity is not IssueSeverity.ERROR for issue in self.errors):
            raise ValueError("errors may only contain ERROR severity issues.")
        if any(issue.severity is not IssueSeverity.WARNING for issue in self.warnings):
            raise ValueError("warnings may only contain WARNING severity issues.")
        if self.error_count < len(self.errors) or self.warning_count < len(self.warnings):
            raise ValueError("error_count/warning_count cannot be below the listed issues.")
        truncated = self.error_count > len(self.errors) or self.warning_count > len(self.warnings)
        if self.issues_truncated != truncated:
            raise ValueError("issues_truncated must reflect whether issue lists were capped.")
        if (self.error_count > 0) != (self.status is DataQualityStatus.INVALID):
            raise ValueError("status must be INVALID if and only if error_count > 0.")
        if self.status is DataQualityStatus.OK and (
            self.incomplete_candle_count > 0 or self.gap_count > 0
        ):
            raise ValueError("status OK is inconsistent with incomplete candles or gaps.")
        if (self.first_candle_time is None) != (self.last_candle_time is None):
            raise ValueError("first_candle_time and last_candle_time must both be set or unset.")
        if (self.first_candle_time is None) != (self.valid_rows == 0):
            raise ValueError("candle timestamps must be set if and only if valid_rows > 0.")
        if (
            self.first_candle_time is not None
            and self.last_candle_time is not None
            and self.first_candle_time > self.last_candle_time
        ):
            raise ValueError("first_candle_time cannot be after last_candle_time.")
        if self.duplicate_count > self.invalid_rows:
            raise ValueError("duplicate_count cannot exceed invalid_rows.")
        if len(self.gaps) > self.gap_count:
            raise ValueError("listed gaps cannot exceed gap_count.")
        return self

    @property
    def is_clean(self) -> bool:
        """True only when the whole dataset has status OK and zero errors.

        Decision readiness is still evaluated per snapshot window by the store; a dataset
        that is not clean can still contain clean windows, but a clean dataset is never
        a substitute for `MarketSnapshot.require_decision_ready()`.
        """
        return self.status is DataQualityStatus.OK and self.error_count == 0
