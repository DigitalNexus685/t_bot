"""Pure, deterministic sequence validation helpers for historical candle series."""

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from tradingbot.data.quality import DataGap, IssueCode, IssueSeverity, ValidationIssue
from tradingbot.domain import Candle

_MAX_LISTED_ROWS = 10


@dataclass(frozen=True, slots=True)
class ParsedRow:
    """A structurally valid candle together with its source row number."""

    row_number: int
    candle: Candle


@dataclass(frozen=True, slots=True)
class SequenceCheckResult:
    """Outcome of duplicate, ordering, and alignment checks (file order preserved)."""

    kept: tuple[ParsedRow, ...]
    rejected_rows: frozenset[int]
    issues: tuple[ValidationIssue, ...]
    duplicate_count: int


def timedelta_to_decimal_seconds(delta: timedelta) -> Decimal:
    """Convert a timedelta to exact `Decimal` seconds without binary floating point."""
    whole_seconds = Decimal(delta.days * 86_400 + delta.seconds)
    return whole_seconds + Decimal(delta.microseconds) / Decimal(1_000_000)


def _format_rows(row_numbers: Sequence[int]) -> str:
    listed = ", ".join(str(number) for number in row_numbers[:_MAX_LISTED_ROWS])
    if len(row_numbers) > _MAX_LISTED_ROWS:
        return f"{listed}, ... ({len(row_numbers)} rows)"
    return listed


def check_sequence(rows: Sequence[ParsedRow], *, source_file: str) -> SequenceCheckResult:
    """Detect duplicates, out-of-order rows, and misaligned intervals without repairing them.

    Behavior (all deterministic, file order preserved, nothing is sorted or merged):
    - Duplicate `open_time`: every occurrence is rejected, so no row is chosen arbitrarily.
    - A row whose `open_time` precedes the previous kept row is rejected as out of order.
    - A row whose step from the previous kept row is not a whole multiple of the timeframe
      is rejected as misaligned/overlapping.
    Interval alignment is relative to consecutive kept candles, not an absolute exchange grid.
    """
    issues: list[ValidationIssue] = []
    rejected: set[int] = set()
    occurrences: dict[datetime, list[int]] = {}
    for row in rows:
        occurrences.setdefault(row.candle.open_time, []).append(row.row_number)

    duplicate_count = 0
    unique_rows: list[ParsedRow] = []
    for row in rows:
        same_time_rows = occurrences[row.candle.open_time]
        if len(same_time_rows) == 1:
            unique_rows.append(row)
            continue
        rejected.add(row.row_number)
        if row.row_number != same_time_rows[0]:
            duplicate_count += 1
        issues.append(
            ValidationIssue(
                severity=IssueSeverity.ERROR,
                code=IssueCode.DUPLICATE_CANDLE,
                message=(
                    f"Duplicate candle open_time {row.candle.open_time.isoformat()} appears on "
                    f"rows {_format_rows(same_time_rows)}; all occurrences are rejected."
                ),
                source_file=source_file,
                row_number=row.row_number,
                column="open_time",
            )
        )

    kept: list[ParsedRow] = []
    previous: Candle | None = None
    for row in unique_rows:
        candle = row.candle
        if previous is not None:
            if candle.open_time < previous.open_time:
                rejected.add(row.row_number)
                issues.append(
                    ValidationIssue(
                        severity=IssueSeverity.ERROR,
                        code=IssueCode.OUT_OF_ORDER,
                        message=(
                            f"open_time {candle.open_time.isoformat()} precedes the previous "
                            f"accepted candle {previous.open_time.isoformat()}; rows must be "
                            "in ascending chronological order."
                        ),
                        source_file=source_file,
                        row_number=row.row_number,
                        column="open_time",
                    )
                )
                continue
            step = candle.timeframe.duration
            if (candle.open_time - previous.open_time) % step != timedelta(0):
                rejected.add(row.row_number)
                issues.append(
                    ValidationIssue(
                        severity=IssueSeverity.ERROR,
                        code=IssueCode.MISALIGNED_INTERVAL,
                        message=(
                            f"open_time {candle.open_time.isoformat()} is not a whole multiple "
                            f"of {candle.timeframe.value} after the previous accepted candle "
                            f"{previous.open_time.isoformat()} (overlap or misalignment)."
                        ),
                        source_file=source_file,
                        row_number=row.row_number,
                        column="open_time",
                    )
                )
                continue
        kept.append(row)
        previous = candle

    return SequenceCheckResult(
        kept=tuple(kept),
        rejected_rows=frozenset(rejected),
        issues=tuple(issues),
        duplicate_count=duplicate_count,
    )


def find_gaps(candles: Sequence[Candle]) -> tuple[DataGap, ...]:
    """Identify missing intervals between consecutive candles (ascending order assumed).

    Missing candles are reported only; no candle, price, or volume is ever synthesized,
    interpolated, or forward-filled. A misaligned step still counts as at least one gap.
    """
    gaps: list[DataGap] = []
    for previous, current in itertools.pairwise(candles):
        step = previous.timeframe.duration
        delta = current.open_time - previous.open_time
        if delta > step:
            missing = -((-(delta - step)) // step)
            gaps.append(
                DataGap(
                    gap_start=previous.close_time,
                    gap_end=current.open_time,
                    missing_count=missing,
                )
            )
    return tuple(gaps)
