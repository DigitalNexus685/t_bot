"""Stage 3 indicator engine: deterministic, Decimal-based, historical calculations only."""

from tradingbot.indicators.engine import (
    calculate_indicator,
    calculate_indicators,
    calculate_indicators_for_snapshot,
)
from tradingbot.indicators.exceptions import (
    IndicatorError,
    IndicatorNotReadyError,
    InvalidIndicatorInputError,
)
from tradingbot.indicators.models import (
    MAX_BOLLINGER_MULTIPLIER,
    MAX_PERIOD,
    AdxSpec,
    AtrSpec,
    BollingerSpec,
    EmaSpec,
    IndicatorPoint,
    IndicatorSeries,
    IndicatorSpec,
    IndicatorStatus,
    RsiSpec,
    SmaSpec,
    describe_spec,
)
from tradingbot.indicators.validation import validate_candle_sequence

__all__ = [
    "MAX_BOLLINGER_MULTIPLIER",
    "MAX_PERIOD",
    "AdxSpec",
    "AtrSpec",
    "BollingerSpec",
    "EmaSpec",
    "IndicatorError",
    "IndicatorNotReadyError",
    "IndicatorPoint",
    "IndicatorSeries",
    "IndicatorSpec",
    "IndicatorStatus",
    "InvalidIndicatorInputError",
    "RsiSpec",
    "SmaSpec",
    "calculate_indicator",
    "calculate_indicators",
    "calculate_indicators_for_snapshot",
    "describe_spec",
    "validate_candle_sequence",
]
