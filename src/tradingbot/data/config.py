"""Typed, immutable configuration for historical CSV datasets (no secrets, safe defaults)."""

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from tradingbot.data.exceptions import DatasetConfigError
from tradingbot.domain import (
    DEFAULT_DECIMAL_LIMITS,
    DataSourceType,
    DecimalLimits,
    SourceIdentifier,
    Symbol,
    Timeframe,
)

_CSV_SUFFIX: Final[str] = ".csv"


class CloseTimeSemantics(StrEnum):
    """How the CSV `close_time` column relates to the domain's exclusive bar end.

    - `EXCLUSIVE` (default): `close_time` equals `open_time + timeframe.duration`.
    - `INCLUSIVE_LAST_MILLISECOND`: vendor-style last instant of the bar (for example
      `12:04:59.999`). Exactly 1 ms is added; the result must still equal the exact bar
      boundary or the row is rejected. No other timestamp adjustment is ever performed.
    """

    EXCLUSIVE = "EXCLUSIVE"
    INCLUSIVE_LAST_MILLISECOND = "INCLUSIVE_LAST_MILLISECOND"


class IncompleteCandlePolicy(StrEnum):
    """Explicit handling for rows whose `is_closed` flag is false.

    - `REJECT` (default): any incomplete candle is a fatal row error.
    - `KEEP_AS_TAIL`: a single incomplete candle is allowed only as the final candle; it is
      kept, flagged, and marks the dataset `INCOMPLETE` (never decision-ready as a bar).
    - `EXCLUDE`: incomplete rows are excluded, counted in `excluded_rows`, and reported.
    """

    REJECT = "REJECT"
    KEEP_AS_TAIL = "KEEP_AS_TAIL"
    EXCLUDE = "EXCLUDE"


class CsvSchema(BaseModel):
    """Mapping from canonical field names to CSV header names.

    The eight OHLCV fields are required columns. `symbol` and `timeframe` columns are
    optional: when present, every row must match the dataset configuration; when absent,
    the configuration values apply to every row. Set either to `None` to ignore that column.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    open_time: str = "open_time"
    close_time: str = "close_time"
    open: str = "open"
    high: str = "high"
    low: str = "low"
    close: str = "close"
    volume: str = "volume"
    is_closed: str = "is_closed"
    symbol: str | None = "symbol"
    timeframe: str | None = "timeframe"

    @field_validator("*")
    @classmethod
    def _strip_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("CSV column names cannot be empty.")
        return stripped

    @model_validator(mode="after")
    def _validate_unique_columns(self) -> Self:
        mapped = [*self.required_columns().values(), *self.optional_columns().values()]
        if len(set(mapped)) != len(mapped):
            raise ValueError("CSV schema must map every canonical field to a unique column name.")
        return self

    def required_columns(self) -> dict[str, str]:
        """Return canonical field name -> CSV header for the required OHLCV columns."""
        return {
            "open_time": self.open_time,
            "close_time": self.close_time,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "is_closed": self.is_closed,
        }

    def optional_columns(self) -> dict[str, str]:
        """Return canonical field name -> CSV header for enabled optional label columns."""
        optional: dict[str, str] = {}
        if self.symbol is not None:
            optional["symbol"] = self.symbol
        if self.timeframe is not None:
            optional["timeframe"] = self.timeframe
        return optional


class HistoricalDatasetConfig(BaseModel):
    """Configuration for loading one historical OHLCV CSV dataset.

    `symbol` and `timeframe` are always supplied here, so a dataset can never be unlabeled.
    `source_type` has no default so synthetic fixtures must be labeled explicitly, and it
    can never claim `EXCHANGE` because CSV files are not live exchange feeds.
    `price_limits` / `volume_limits` bound the digits and scale of CSV decimals; they may be
    narrower than, but never wider than, the domain ceiling `DEFAULT_DECIMAL_LIMITS`.
    `strict=True` raises on any fatal error; `strict=False` is a diagnostic mode that
    returns valid rows plus an INVALID report which can never be decision-ready.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    path: Path
    symbol: Symbol
    timeframe: Timeframe
    source_type: DataSourceType
    exchange: SourceIdentifier = "unknown"
    source: SourceIdentifier = "csv"
    csv_schema: CsvSchema = Field(default_factory=CsvSchema)
    close_time_semantics: CloseTimeSemantics = CloseTimeSemantics.EXCLUSIVE
    incomplete_candle_policy: IncompleteCandlePolicy = IncompleteCandlePolicy.REJECT
    strict: bool = True
    gaps_are_fatal: bool = False
    max_reported_issues: int = Field(default=1000, ge=1, le=100_000)
    price_limits: DecimalLimits = DEFAULT_DECIMAL_LIMITS
    volume_limits: DecimalLimits = DEFAULT_DECIMAL_LIMITS

    @field_validator("price_limits", "volume_limits")
    @classmethod
    def _require_limits_within_domain_ceiling(cls, value: DecimalLimits) -> DecimalLimits:
        return value.require_within(DEFAULT_DECIMAL_LIMITS)

    @field_validator("path")
    @classmethod
    def _require_csv_path(cls, value: Path) -> Path:
        if value.suffix.lower() != _CSV_SUFFIX:
            raise ValueError(f"Dataset path must be a {_CSV_SUFFIX} file, got {value.name!r}.")
        return value

    @field_validator("source_type")
    @classmethod
    def _reject_exchange_source(cls, value: DataSourceType) -> DataSourceType:
        if value is DataSourceType.EXCHANGE:
            raise ValueError(
                "CSV datasets must use source_type HISTORICAL_FILE or SYNTHETIC, not EXCHANGE."
            )
        return value


def summarize_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def load_dataset_configs(config_file: Path | str) -> tuple[HistoricalDatasetConfig, ...]:
    """Load dataset configurations from a YAML file with a top-level `datasets:` list.

    Relative dataset `path` values resolve against the YAML file's directory. Unknown keys
    (including anything credential-like) are rejected by the strict models.
    """
    file_path = Path(config_file)
    try:
        parsed: object = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        raise DatasetConfigError(f"Failed to read dataset config {file_path}: {exc}") from exc

    if not isinstance(parsed, Mapping) or set(parsed) != {"datasets"}:
        raise DatasetConfigError(
            f"Dataset config {file_path} must contain only a top-level 'datasets' list."
        )
    entries: object = parsed["datasets"]
    if not isinstance(entries, list) or not entries:
        raise DatasetConfigError(f"'datasets' in {file_path} must be a non-empty list.")

    configs: list[HistoricalDatasetConfig] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise DatasetConfigError(f"datasets[{index}] in {file_path} must be a mapping.")
        data: dict[str, Any] = {str(key): value for key, value in entry.items()}
        raw_path = data.get("path")
        if isinstance(raw_path, str):
            candidate = Path(raw_path)
            data["path"] = candidate if candidate.is_absolute() else file_path.parent / candidate
        try:
            configs.append(HistoricalDatasetConfig.model_validate(data))
        except ValidationError as exc:
            raise DatasetConfigError(
                f"Invalid datasets[{index}] in {file_path}: {summarize_validation_error(exc)}"
            ) from None
    return tuple(configs)
