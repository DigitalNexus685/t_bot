"""In-memory historical candle store: provider, repository, and look-ahead-safe snapshots."""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from pydantic import TypeAdapter

from tradingbot.data.csv_loader import DatasetLoadResult
from tradingbot.data.exceptions import (
    CandleConflictError,
    DuplicateDatasetError,
    InsufficientHistoryError,
    ReadOnlySeriesError,
    UnknownDatasetError,
)
from tradingbot.data.quality import DataQualityReport
from tradingbot.data.validation import find_gaps, timedelta_to_decimal_seconds
from tradingbot.domain import (
    Candle,
    DataFreshness,
    DataQualityStatus,
    MarketSnapshot,
    Symbol,
    Timeframe,
    parse_utc_datetime,
)

_SYMBOL_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(Symbol)

type _SeriesKey = tuple[str, Timeframe]


def _open_time(candle: Candle) -> datetime:
    return candle.open_time


def _close_time(candle: Candle) -> datetime:
    return candle.close_time


@dataclass(frozen=True, slots=True)
class _Series:
    """Immutable candle series; `report` is set only for series from a loaded dataset."""

    candles: tuple[Candle, ...]
    report: DataQualityReport | None
    usable: bool


def _normalize_symbol(symbol: str) -> str:
    return _SYMBOL_ADAPTER.validate_python(symbol)


def _to_utc(value: datetime, name: str) -> datetime:
    try:
        return parse_utc_datetime(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be timezone-aware: {exc}") from exc


class HistoricalCandleStore:
    """Read-only-by-default access layer over validated historical candles.

    Implements both the `MarketDataProvider` and `CandleRepository` protocols.

    - Series are keyed by `(symbol, timeframe)`; one dataset per key.
    - All reads return new immutable tuples in ascending `open_time` order; stored data is
      never mutated by reads.
    - Series that came from a loaded dataset are read-only; `save_candles` only extends
      series created through the repository itself.
    - Not thread-safe; intended for deterministic single-threaded historical workflows.
    """

    def __init__(self) -> None:
        self._series: dict[_SeriesKey, _Series] = {}

    # ------------------------------------------------------------------ registration

    def add_dataset(self, result: DatasetLoadResult) -> None:
        """Register a loaded dataset. A series whose status is INVALID is marked unusable."""
        report = result.report
        key: _SeriesKey = (report.symbol, report.timeframe)
        if key in self._series:
            raise DuplicateDatasetError(
                f"A dataset for {report.symbol} {report.timeframe.value} is already registered."
            )
        self._series[key] = _Series(
            candles=result.candles,
            report=report,
            usable=report.status is not DataQualityStatus.INVALID,
        )

    def datasets(self) -> tuple[tuple[str, Timeframe], ...]:
        """Return registered `(symbol, timeframe)` keys in deterministic order."""
        return tuple(sorted(self._series, key=lambda key: (key[0], key[1].value)))

    def get_report(self, symbol: str, timeframe: Timeframe) -> DataQualityReport | None:
        """Return the quality report of a loaded dataset (None for repository-built series)."""
        return self._require_series(symbol, timeframe).report

    # ------------------------------------------------------------------ providers

    def fetch_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
        *,
        include_incomplete: bool = False,
    ) -> tuple[Candle, ...]:
        """Return candles fully contained in `[start, end)`, ascending by `open_time`.

        A candle is included only when `start <= open_time` and `close_time <= end`, so a bar
        still forming at `end` is never returned. Incomplete candles are excluded unless
        `include_incomplete` is set.
        """
        start_utc = _to_utc(start, "start")
        end_utc = _to_utc(end, "end")
        if end_utc <= start_utc:
            raise ValueError("end must be after start.")
        series = self._require_series(symbol, timeframe)
        first = bisect_left(series.candles, start_utc, key=_open_time)
        selected: list[Candle] = []
        for candle in series.candles[first:]:
            if candle.open_time >= end_utc:
                break
            if candle.close_time > end_utc:
                continue
            if candle.is_closed or include_incomplete:
                selected.append(candle)
        return tuple(selected)

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> Sequence[Candle]:
        """`CandleRepository` read: identical semantics to `fetch_candles`."""
        return self.fetch_candles(symbol, timeframe, start, end)

    # ------------------------------------------------------------------ repository

    def save_candles(self, candles: Sequence[Candle]) -> int:
        """Idempotently insert candles into repository-built series; return newly written count.

        Identical re-saves are no-ops. A candle that conflicts with a stored candle at the same
        `open_time`, or is not aligned to the series' timeframe grid, raises
        `CandleConflictError`. Loaded datasets are immutable (`ReadOnlySeriesError`). The batch
        is atomic: nothing is stored if any candle is rejected.
        """
        pending: dict[_SeriesKey, dict[datetime, Candle]] = {}
        anchors: dict[_SeriesKey, datetime] = {}
        written = 0
        for candle in candles:
            key: _SeriesKey = (candle.symbol, candle.timeframe)
            existing_series = self._series.get(key)
            if existing_series is not None and existing_series.report is not None:
                raise ReadOnlySeriesError(
                    f"Series {candle.symbol} {candle.timeframe.value} comes from a loaded dataset "
                    "and is read-only."
                )
            bucket = pending.get(key)
            if bucket is None:
                bucket = (
                    {stored.open_time: stored for stored in existing_series.candles}
                    if existing_series is not None
                    else {}
                )
                pending[key] = bucket
                anchors[key] = (
                    existing_series.candles[0].open_time
                    if existing_series is not None and existing_series.candles
                    else candle.open_time
                )
            stored_candle = bucket.get(candle.open_time)
            if stored_candle is not None:
                if stored_candle != candle:
                    raise CandleConflictError(
                        f"Conflicting candle for {candle.symbol} {candle.timeframe.value} at "
                        f"{candle.open_time.isoformat()}."
                    )
                continue
            if (candle.open_time - anchors[key]) % candle.timeframe.duration != timedelta(0):
                raise CandleConflictError(
                    f"Candle {candle.symbol} {candle.timeframe.value} at "
                    f"{candle.open_time.isoformat()} is not aligned to the series interval grid."
                )
            bucket[candle.open_time] = candle
            written += 1
        for key, bucket in pending.items():
            ordered = tuple(bucket[open_time] for open_time in sorted(bucket))
            self._series[key] = _Series(candles=ordered, report=None, usable=True)
        return written

    # ------------------------------------------------------------------ snapshots

    def create_snapshot(
        self,
        symbol: str,
        timeframe: Timeframe,
        as_of: datetime,
        lookback: int,
        *,
        max_staleness: timedelta | None = None,
        include_incomplete_tail: bool = False,
    ) -> MarketSnapshot:
        """Build a `MarketSnapshot` using only data knowable at `as_of` (no look-ahead).

        - Only closed candles with `close_time <= as_of` are used; `lookback` counts them.
        - An incomplete tail candle is added only when `include_incomplete_tail` is set and it
          opened at or before `as_of`; the snapshot is then `INCOMPLETE`.
        - Quality precedence: INVALID (unusable series) > INCOMPLETE > GAP_DETECTED (hidden
          gaps in the window) > STALE > DEGRADED (fewer than `lookback` candles) > OK.
        - Freshness `latest_bar_time` is the `close_time` of the latest closed candle;
          `max_staleness` defaults to one timeframe duration.
        - Regime is `UNKNOWN` and features are empty (Stage 3+ responsibility).

        Callers must still invoke `MarketSnapshot.require_decision_ready()` before use.
        """
        if lookback < 1:
            raise ValueError("lookback must be at least 1.")
        if max_staleness is not None and max_staleness <= timedelta(0):
            raise ValueError("max_staleness must be positive.")
        as_of_utc = _to_utc(as_of, "as_of")
        series = self._require_series(symbol, timeframe)

        known_count = bisect_right(series.candles, as_of_utc, key=_close_time)
        window: list[Candle] = []
        for candle in reversed(series.candles[:known_count]):
            if candle.is_closed:
                window.append(candle)
                if len(window) == lookback:
                    break
        if not window:
            raise InsufficientHistoryError(
                f"No closed {timeframe.value} candle for {_normalize_symbol(symbol)} is "
                f"available at or before {as_of_utc.isoformat()}."
            )
        window.reverse()
        latest_closed = window[-1]

        tail_included = False
        if include_incomplete_tail and series.candles:
            tail = series.candles[-1]
            if (
                not tail.is_closed
                and tail.open_time > latest_closed.open_time
                and tail.open_time <= as_of_utc
            ):
                window.append(tail)
                tail_included = True

        limit = max_staleness if max_staleness is not None else timeframe.duration
        age = as_of_utc - latest_closed.close_time
        is_stale = age > limit
        freshness = DataFreshness(
            as_of=as_of_utc,
            latest_bar_time=latest_closed.close_time,
            age_seconds=timedelta_to_decimal_seconds(age),
            max_allowed_staleness_seconds=timedelta_to_decimal_seconds(limit),
            is_stale=is_stale,
        )

        quality = self._snapshot_quality(
            usable=series.usable,
            tail_included=tail_included,
            has_gap=bool(find_gaps(window)),
            is_stale=is_stale,
            is_short=len(window) - (1 if tail_included else 0) < lookback,
        )
        return MarketSnapshot(
            symbol=latest_closed.symbol,
            timeframe=timeframe,
            timestamp=as_of_utc,
            candles=tuple(window),
            quality=quality,
            freshness=freshness,
        )

    @staticmethod
    def _snapshot_quality(
        *,
        usable: bool,
        tail_included: bool,
        has_gap: bool,
        is_stale: bool,
        is_short: bool,
    ) -> DataQualityStatus:
        if not usable:
            return DataQualityStatus.INVALID
        if tail_included:
            return DataQualityStatus.INCOMPLETE
        if has_gap:
            return DataQualityStatus.GAP_DETECTED
        if is_stale:
            return DataQualityStatus.STALE
        if is_short:
            return DataQualityStatus.DEGRADED
        return DataQualityStatus.OK

    # ------------------------------------------------------------------ internals

    def _require_series(self, symbol: str, timeframe: Timeframe) -> _Series:
        normalized = _normalize_symbol(symbol)
        series = self._series.get((normalized, timeframe))
        if series is None:
            raise UnknownDatasetError(f"No data registered for {normalized} {timeframe.value}.")
        return series
