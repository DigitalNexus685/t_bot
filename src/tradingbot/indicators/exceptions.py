"""Descriptive exception hierarchy for the indicator engine."""


class IndicatorError(Exception):
    """Base exception for all indicator engine failures."""


class InvalidIndicatorInputError(IndicatorError, ValueError):
    """Raised when the candle sequence or request is unsafe to calculate indicators from.

    The engine never repairs input: duplicates, ordering errors, gaps, incomplete candles,
    mixed instruments, and look-ahead data are all rejected with this error.
    """


class IndicatorNotReadyError(IndicatorError):
    """Raised when a warm-up (unavailable) indicator value is used as if it were ready."""
