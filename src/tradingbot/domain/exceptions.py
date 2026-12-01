"""Domain-level exception hierarchy independent of infrastructure and exchanges."""


class TradingBotDomainError(Exception):
    """Base exception for all domain rule and contract violations."""


class DomainValidationError(TradingBotDomainError, ValueError):
    """Raised when a domain value or entity violates a business invariant."""


class DecimalBoundsError(DomainValidationError):
    """Raised when a Decimal exceeds configured size, exponent, scale, or precision bounds."""


class CandleIntegrityError(DomainValidationError):
    """Raised when candle OHLCV or timestamp boundaries are inconsistent."""


class IncompleteCandleError(TradingBotDomainError):
    """Raised when an unclosed/incomplete candle is used where a closed bar is required."""


class StaleMarketDataError(TradingBotDomainError):
    """Raised when market snapshot data is stale, degraded, or missing required bars."""


class InvalidStateTransitionError(TradingBotDomainError):
    """Raised when an order or position attempts an illegal lifecycle state transition."""


class RiskVetoError(TradingBotDomainError):
    """Raised when an action attempts to proceed without an approved RiskDecision."""


class OrderReconciliationError(DomainValidationError):
    """Raised when execution fills, quantities, or order states fail reconciliation."""
