"""Stage 2 market-data layer: historical CSV loading, validation, quality reports, access."""

from tradingbot.data.config import (
    CloseTimeSemantics,
    CsvSchema,
    HistoricalDatasetConfig,
    IncompleteCandlePolicy,
    load_dataset_configs,
)
from tradingbot.data.csv_loader import DatasetLoadResult, load_historical_csv
from tradingbot.data.exceptions import (
    CandleConflictError,
    DatasetConfigError,
    DatasetFileError,
    DatasetValidationError,
    DuplicateDatasetError,
    InsufficientHistoryError,
    MarketDataError,
    ReadOnlySeriesError,
    UnknownDatasetError,
)
from tradingbot.data.quality import (
    DataGap,
    DataQualityReport,
    IssueCode,
    IssueSeverity,
    ValidationIssue,
)
from tradingbot.data.store import HistoricalCandleStore

__all__ = [
    "CandleConflictError",
    "CloseTimeSemantics",
    "CsvSchema",
    "DataGap",
    "DataQualityReport",
    "DatasetConfigError",
    "DatasetFileError",
    "DatasetLoadResult",
    "DatasetValidationError",
    "DuplicateDatasetError",
    "HistoricalCandleStore",
    "HistoricalDatasetConfig",
    "IncompleteCandlePolicy",
    "InsufficientHistoryError",
    "IssueCode",
    "IssueSeverity",
    "MarketDataError",
    "ReadOnlySeriesError",
    "UnknownDatasetError",
    "ValidationIssue",
    "load_dataset_configs",
    "load_historical_csv",
]
