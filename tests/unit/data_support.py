"""Shared deterministic helpers for Stage 2 market-data tests (no network, temp files only)."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tradingbot.data import (
    DatasetLoadResult,
    HistoricalDatasetConfig,
    load_historical_csv,
)
from tradingbot.domain import DataSourceType, Timeframe

CSV_HEADER = "symbol,timeframe,open_time,close_time,open,high,low,close,volume,is_closed"
BASE_OPEN = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
STEP = timedelta(minutes=5)
NAIVE_TIME = datetime.fromisoformat("2026-01-15T12:00:00")  # deliberately timezone-naive


def iso_z(moment: datetime) -> str:
    """Format a UTC datetime as a deterministic ISO-8601 string with a `Z` suffix."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def open_at(index: int) -> datetime:
    return BASE_OPEN + index * STEP


def csv_line(
    index: int,
    *,
    symbol: str = "BTC/USDT",
    timeframe: str = "5m",
    open_time: str | None = None,
    close_time: str | None = None,
    open_: str | None = None,
    high: str | None = None,
    low: str | None = None,
    close: str | None = None,
    volume: str = "12.500",
    is_closed: str = "true",
) -> str:
    """Build one canonical CSV data line for candle `index` (5-minute grid)."""
    opened = open_at(index)
    values = [
        symbol,
        timeframe,
        open_time if open_time is not None else iso_z(opened),
        close_time if close_time is not None else iso_z(opened + STEP),
        open_ if open_ is not None else f"{100 + index}.10",
        high if high is not None else f"{100 + index}.90",
        low if low is not None else f"{100 + index}.05",
        close if close is not None else f"{100 + index}.50",
        volume,
        is_closed,
    ]
    return ",".join(values)


def write_csv(path: Path, lines: Sequence[str], *, header: str = CSV_HEADER) -> Path:
    """Write header plus lines with LF endings."""
    path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8", newline="")
    return path


def make_config(path: Path, **overrides: object) -> HistoricalDatasetConfig:
    """Build a dataset config with safe synthetic defaults, applying overrides."""
    values: dict[str, object] = {
        "path": path,
        "symbol": "BTC/USDT",
        "timeframe": Timeframe.M5,
        "source_type": DataSourceType.SYNTHETIC,
    }
    values.update(overrides)
    return HistoricalDatasetConfig.model_validate(values)


def load_lines(
    tmp_path: Path,
    lines: Sequence[str],
    *,
    header: str = CSV_HEADER,
    name: str = "data.csv",
    **overrides: object,
) -> DatasetLoadResult:
    """Write `lines` to a temp CSV and load it with the given config overrides."""
    path = write_csv(tmp_path / name, lines, header=header)
    return load_historical_csv(make_config(path, **overrides))


def clean_lines(count: int, *, start: int = 0) -> list[str]:
    return [csv_line(index) for index in range(start, start + count)]


__all__ = [
    "BASE_OPEN",
    "CSV_HEADER",
    "NAIVE_TIME",
    "STEP",
    "clean_lines",
    "csv_line",
    "iso_z",
    "load_lines",
    "make_config",
    "open_at",
    "write_csv",
]
