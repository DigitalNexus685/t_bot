"""Order intent and execution report contracts (no exchange connectivity)."""

from decimal import Decimal
from typing import Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tradingbot.domain.enums import OrderIntentAction, OrderSide, OrderStatus, OrderType
from tradingbot.domain.exceptions import OrderReconciliationError
from tradingbot.domain.primitives import (
    ExactDecimal,
    NonEmptyStr,
    NonNegativeDecimal,
    PositiveDecimal,
    Symbol,
    UtcDatetime,
    exact_add,
    exact_sum,
    new_domain_id,
)


class OrderIntent(BaseModel):
    """Immutable proposed order action requiring standalone `RiskDecision` approval.

    An `OrderIntent` is pure data: it never connects to an exchange or submits an order.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    intent_id: NonEmptyStr = Field(default_factory=new_domain_id)
    signal_id: NonEmptyStr
    symbol: Symbol
    action: OrderIntentAction
    side: OrderSide
    order_type: OrderType
    quantity: PositiveDecimal
    limit_price: PositiveDecimal | None = None
    reduce_only: bool = False
    idempotency_key: NonEmptyStr
    timestamp: UtcDatetime

    @model_validator(mode="after")
    def _validate_order_intent_invariants(self) -> Self:
        match self.order_type:
            case OrderType.LIMIT:
                if self.limit_price is None:
                    raise ValueError("LIMIT OrderIntent requires an explicit limit_price.")
            case OrderType.MARKET:
                if self.limit_price is not None:
                    raise ValueError("MARKET OrderIntent must not specify limit_price.")
            case _ as unreachable:
                assert_never(unreachable)

        if self.action is OrderIntentAction.OPEN and self.reduce_only:
            raise ValueError("OrderIntent with action=OPEN cannot set reduce_only=True.")

        return self


class OrderFill(BaseModel):
    """Individual execution fill slice for partial or complete order auditability."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fill_id: NonEmptyStr
    price: PositiveDecimal
    quantity: PositiveDecimal
    fee: NonNegativeDecimal = Decimal("0")
    fee_asset: str | None = None
    timestamp: UtcDatetime

    @field_validator("fee_asset")
    @classmethod
    def _normalize_fee_asset(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip().upper()
        return stripped or None

    @model_validator(mode="after")
    def _validate_fill_fee(self) -> Self:
        if self.fee > Decimal("0") and self.fee_asset is None:
            raise ValueError("OrderFill with non-zero fee requires fee_asset.")
        return self


class ExecutionReport(BaseModel):
    """Normalized execution state update from a simulated or sandbox adapter."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: NonEmptyStr
    intent_id: NonEmptyStr
    idempotency_key: NonEmptyStr
    symbol: Symbol
    side: OrderSide
    order_type: OrderType
    status: OrderStatus
    ordered_quantity: PositiveDecimal
    filled_quantity: NonNegativeDecimal
    remaining_quantity: NonNegativeDecimal
    average_fill_price: PositiveDecimal | None = None
    fee_total: NonNegativeDecimal = Decimal("0")
    fee_asset: str | None = None
    slippage_estimate: ExactDecimal | None = None
    fills: tuple[OrderFill, ...] = ()
    exchange_order_id: str | None = None
    reject_reason: str | None = None
    timestamp: UtcDatetime

    @field_validator("fee_asset")
    @classmethod
    def _normalize_fee_asset(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip().upper()
        return stripped or None

    @field_validator("exchange_order_id", "reject_reason")
    @classmethod
    def _normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def _validate_execution_report_invariants(self) -> Self:
        if exact_add(self.filled_quantity, self.remaining_quantity) != self.ordered_quantity:
            raise OrderReconciliationError(
                f"Quantity conservation failed: filled_quantity ({self.filled_quantity}) + "
                f"remaining_quantity ({self.remaining_quantity}) != "
                f"ordered_quantity ({self.ordered_quantity})."
            )

        if self.filled_quantity > Decimal("0") and self.average_fill_price is None:
            raise OrderReconciliationError(
                "ExecutionReport with filled_quantity > 0 requires average_fill_price."
            )
        if self.filled_quantity == Decimal("0") and self.average_fill_price is not None:
            raise OrderReconciliationError(
                "ExecutionReport with filled_quantity == 0 must not set average_fill_price."
            )

        if self.fee_total > Decimal("0") and self.fee_asset is None:
            raise OrderReconciliationError("ExecutionReport with fee_total > 0 requires fee_asset.")

        if self.fills:
            fills_sum = exact_sum(fill.quantity for fill in self.fills)
            if fills_sum != self.filled_quantity:
                raise OrderReconciliationError(
                    f"Sum of OrderFill quantities ({fills_sum}) mismatches "
                    f"filled_quantity ({self.filled_quantity})."
                )

        match self.status:
            case OrderStatus.CREATED | OrderStatus.SUBMITTED | OrderStatus.OPEN:
                if self.filled_quantity != Decimal("0"):
                    raise OrderReconciliationError(
                        f"Status {self.status.value} requires filled_quantity == 0, "
                        f"got {self.filled_quantity}."
                    )
            case OrderStatus.PARTIALLY_FILLED:
                if self.filled_quantity <= Decimal("0") or self.remaining_quantity <= Decimal("0"):
                    raise OrderReconciliationError(
                        "Status PARTIALLY_FILLED requires 0 < filled_quantity < ordered_quantity."
                    )
            case OrderStatus.FILLED:
                if (
                    self.filled_quantity != self.ordered_quantity
                    or self.remaining_quantity != Decimal("0")
                ):
                    raise OrderReconciliationError(
                        "Status FILLED requires filled_quantity == ordered_quantity and "
                        "remaining_quantity == 0."
                    )
            case OrderStatus.CANCELED | OrderStatus.EXPIRED:
                if self.filled_quantity >= self.ordered_quantity:
                    raise OrderReconciliationError(
                        f"Status {self.status.value} requires filled_quantity < ordered_quantity."
                    )
            case OrderStatus.REJECTED:
                if self.filled_quantity != Decimal("0"):
                    raise OrderReconciliationError("Status REJECTED requires filled_quantity == 0.")
            case _ as unreachable:
                assert_never(unreachable)

        return self
