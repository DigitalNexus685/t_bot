"""Canonical exchange-independent domain enumerations."""

from datetime import timedelta
from enum import StrEnum
from typing import assert_never


class Timeframe(StrEnum):
    """Supported normalized candle intervals."""

    M1 = "1m"
    M3 = "3m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H2 = "2h"
    H4 = "4h"
    H6 = "6h"
    H12 = "12h"
    D1 = "1d"
    W1 = "1w"

    @property
    def duration(self) -> timedelta:
        """Return exact bar duration for half-open `[open_time, close_time)` validation."""
        match self:
            case Timeframe.M1:
                return timedelta(minutes=1)
            case Timeframe.M3:
                return timedelta(minutes=3)
            case Timeframe.M5:
                return timedelta(minutes=5)
            case Timeframe.M15:
                return timedelta(minutes=15)
            case Timeframe.M30:
                return timedelta(minutes=30)
            case Timeframe.H1:
                return timedelta(hours=1)
            case Timeframe.H2:
                return timedelta(hours=2)
            case Timeframe.H4:
                return timedelta(hours=4)
            case Timeframe.H6:
                return timedelta(hours=6)
            case Timeframe.H12:
                return timedelta(hours=12)
            case Timeframe.D1:
                return timedelta(days=1)
            case Timeframe.W1:
                return timedelta(weeks=1)
            case _ as unreachable:
                assert_never(unreachable)


class Regime(StrEnum):
    """Standardized market regime classification states."""

    UPTREND = "UPTREND"
    DOWNTREND = "DOWNTREND"
    RANGE = "RANGE"
    EXPANSION = "EXPANSION"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    UNKNOWN = "UNKNOWN"


class DataQualityStatus(StrEnum):
    """Health and completeness state of market data in a snapshot."""

    OK = "OK"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    GAP_DETECTED = "GAP_DETECTED"
    INCOMPLETE = "INCOMPLETE"
    INVALID = "INVALID"


class DataSourceType(StrEnum):
    """Provenance category distinguishing live/exchange feeds from synthetic fixtures."""

    EXCHANGE = "EXCHANGE"
    HISTORICAL_FILE = "HISTORICAL_FILE"
    SYNTHETIC = "SYNTHETIC"


class SignalSide(StrEnum):
    """Directional proposal emitted by a strategy."""

    LONG = "LONG"
    SHORT = "SHORT"
    FLAT = "FLAT"


class EntryType(StrEnum):
    """Proposed entry mechanism or trigger archetype for a strategy signal."""

    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    BREAKOUT = "BREAKOUT"
    PULLBACK = "PULLBACK"
    REVERSAL = "REVERSAL"
    NONE = "NONE"


class OrderIntentAction(StrEnum):
    """Portfolio risk intent distinguishing opening exposure from reducing/closing."""

    OPEN = "OPEN"
    REDUCE = "REDUCE"
    CLOSE = "CLOSE"


class OrderSide(StrEnum):
    """Executable order book side."""

    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    """Supported order execution instruction types."""

    MARKET = "MARKET"
    LIMIT = "LIMIT"


class OrderStatus(StrEnum):
    """Normalized order lifecycle states."""

    CREATED = "CREATED"
    SUBMITTED = "SUBMITTED"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class InstrumentType(StrEnum):
    """Market structure classification (MVP begins strictly with spot markets)."""

    SPOT = "SPOT"


class PositionSide(StrEnum):
    """Directional exposure of a portfolio position."""

    LONG = "LONG"
    SHORT = "SHORT"


class PositionStatus(StrEnum):
    """Lifecycle state of a tracked portfolio position."""

    OPEN = "OPEN"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"


class RiskDecisionStatus(StrEnum):
    """Explicit outcome of standalone risk evaluation."""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RiskRejectionCode(StrEnum):
    """Machine-readable audit codes for risk engine vetoes."""

    TRADING_DISABLED = "TRADING_DISABLED"
    KILL_SWITCH_ACTIVE = "KILL_SWITCH_ACTIVE"
    LIVE_TRADING_PROHIBITED = "LIVE_TRADING_PROHIBITED"
    STALE_MARKET_DATA = "STALE_MARKET_DATA"
    INCOMPLETE_CANDLE = "INCOMPLETE_CANDLE"
    DATA_QUALITY_VETO = "DATA_QUALITY_VETO"
    REGIME_VETO = "REGIME_VETO"
    SPREAD_LIMIT_EXCEEDED = "SPREAD_LIMIT_EXCEEDED"
    SLIPPAGE_LIMIT_EXCEEDED = "SLIPPAGE_LIMIT_EXCEEDED"
    INSUFFICIENT_LIQUIDITY = "INSUFFICIENT_LIQUIDITY"
    INVALID_STOP_DISTANCE = "INVALID_STOP_DISTANCE"
    RISK_BUDGET_EXCEEDED = "RISK_BUDGET_EXCEEDED"
    MAX_OPEN_RISK_EXCEEDED = "MAX_OPEN_RISK_EXCEEDED"
    DAILY_LOSS_LIMIT_REACHED = "DAILY_LOSS_LIMIT_REACHED"
    WEEKLY_LOSS_LIMIT_REACHED = "WEEKLY_LOSS_LIMIT_REACHED"
    MAX_DRAWDOWN_REACHED = "MAX_DRAWDOWN_REACHED"
    MAX_POSITIONS_REACHED = "MAX_POSITIONS_REACHED"
    EXPOSURE_LIMIT_EXCEEDED = "EXPOSURE_LIMIT_EXCEEDED"
    PRECISION_OR_MIN_NOTIONAL_VETO = "PRECISION_OR_MIN_NOTIONAL_VETO"
    POSITION_CONFLICT = "POSITION_CONFLICT"
    UNRECONCILED_EXCHANGE_STATE = "UNRECONCILED_EXCHANGE_STATE"
