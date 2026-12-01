"""Spot-first portfolio position contract."""

from decimal import Decimal
from typing import Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.domain.enums import InstrumentType, PositionSide, PositionStatus
from tradingbot.domain.primitives import (
    ExactDecimal,
    NonEmptyStr,
    NonNegativeDecimal,
    PositiveDecimal,
    Symbol,
    UtcDatetime,
    new_domain_id,
)


class Position(BaseModel):
    """Immutable snapshot of a tracked portfolio position.

    MVP market boundary:
    - Defaults to `InstrumentType.SPOT`.
    - Spot markets do not implicitly allow `SHORT` positions or leveraged margin exposure.
    - Note on `stop_price`: unlike initial `Signal.proposed_stop`, an active open position may
      trail `stop_price` past `average_entry_price` once in profit.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    position_id: NonEmptyStr = Field(default_factory=new_domain_id)
    symbol: Symbol
    instrument_type: InstrumentType = InstrumentType.SPOT
    side: PositionSide
    status: PositionStatus
    quantity: NonNegativeDecimal
    average_entry_price: PositiveDecimal
    stop_price: PositiveDecimal | None = None
    target_price: PositiveDecimal | None = None
    unrealized_pnl: ExactDecimal | None = None
    realized_pnl: ExactDecimal = Decimal("0")
    strategy_id: NonEmptyStr
    opened_at: UtcDatetime
    updated_at: UtcDatetime
    closed_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _validate_position_invariants(self) -> Self:
        match self.instrument_type:
            case InstrumentType.SPOT:
                if self.side is PositionSide.SHORT:
                    raise ValueError(
                        "SHORT positions are prohibited on SPOT instruments without explicit "
                        "margin or derivatives support."
                    )
            case _ as unreachable_instrument:
                assert_never(unreachable_instrument)

        if self.updated_at < self.opened_at:
            raise ValueError(
                f"Position updated_at ({self.updated_at.isoformat()}) cannot precede "
                f"opened_at ({self.opened_at.isoformat()})."
            )

        if self.closed_at is not None:
            if self.closed_at < self.opened_at:
                raise ValueError("Position closed_at cannot precede opened_at.")
            if self.updated_at < self.closed_at:
                raise ValueError("Position updated_at cannot precede closed_at.")

        match self.status:
            case PositionStatus.OPEN | PositionStatus.CLOSING:
                if self.quantity <= Decimal("0"):
                    raise ValueError(
                        f"Position with status={self.status.value} requires quantity > 0."
                    )
                if self.closed_at is not None:
                    raise ValueError(
                        f"Position with status={self.status.value} must have closed_at=None."
                    )
            case PositionStatus.CLOSED:
                if self.quantity != Decimal("0"):
                    raise ValueError("CLOSED position must have quantity == 0.")
                if self.closed_at is None:
                    raise ValueError("CLOSED position requires closed_at timestamp.")
                if self.unrealized_pnl is not None and self.unrealized_pnl != Decimal("0"):
                    raise ValueError("CLOSED position cannot carry non-zero unrealized_pnl.")
            case _ as unreachable:
                assert_never(unreachable)

        return self
