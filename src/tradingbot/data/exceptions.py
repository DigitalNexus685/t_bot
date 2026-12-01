"""Descriptive exception hierarchy for the market-data layer."""

from tradingbot.data.quality import DataQualityReport


class MarketDataError(Exception):
    """Base exception for all market-data infrastructure failures."""


class DatasetFileError(MarketDataError):
    """Raised when a dataset file is missing, unreadable, or not valid UTF-8."""


class DatasetConfigError(MarketDataError):
    """Raised when a dataset configuration file is unreadable or invalid."""


class DatasetValidationError(MarketDataError):
    """Raised in strict mode when a dataset has fatal validation errors.

    The full `DataQualityReport` is attached so every error stays traceable to a file/row.
    """

    def __init__(self, message: str, report: DataQualityReport) -> None:
        super().__init__(message)
        self.report: DataQualityReport = report


class DuplicateDatasetError(MarketDataError):
    """Raised when a second dataset is registered for an existing symbol/timeframe."""


class UnknownDatasetError(MarketDataError):
    """Raised when no data is registered for a requested symbol/timeframe."""


class CandleConflictError(MarketDataError):
    """Raised when a saved candle conflicts with, or is misaligned against, stored candles."""


class ReadOnlySeriesError(MarketDataError):
    """Raised when saving candles into a series backed by an immutable loaded dataset."""


class InsufficientHistoryError(MarketDataError):
    """Raised when a snapshot cannot be built because no closed candle is available."""
