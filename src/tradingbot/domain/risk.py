"""Standalone auditable risk evaluation contracts."""

from decimal import Decimal
from typing import Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tradingbot.domain.enums import RiskDecisionStatus, RiskRejectionCode
from tradingbot.domain.exceptions import RiskVetoError
from tradingbot.domain.primitives import (
    NonEmptyStr,
    NonNegativeDecimal,
    Symbol,
    UtcDatetime,
    new_domain_id,
)


class RiskLimitsSnapshot(BaseModel):
    """Point-in-time snapshot of portfolio risk metrics and active limits at decision time."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    equity: NonNegativeDecimal
    risk_fraction: NonNegativeDecimal
    max_total_open_risk: NonNegativeDecimal
    current_open_risk: NonNegativeDecimal
    daily_realized_loss_fraction: NonNegativeDecimal = Decimal("0")
    weekly_realized_loss_fraction: NonNegativeDecimal = Decimal("0")
    current_drawdown_fraction: NonNegativeDecimal = Decimal("0")
    open_positions_count: int = Field(default=0, ge=0)
    max_positions: int = Field(ge=1)
    kill_switch_engaged: bool = False
    trading_enabled: bool = True


class RiskDecision(BaseModel):
    """Explicit, independently auditable risk approval or veto record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decision_id: NonEmptyStr = Field(default_factory=new_domain_id)
    signal_id: str | None = None
    intent_id: str | None = None
    symbol: Symbol
    status: RiskDecisionStatus
    approved_quantity: NonNegativeDecimal
    is_reduce_only: bool = False
    reason_codes: tuple[RiskRejectionCode, ...] = ()
    rationale: str = ""
    limits_snapshot: RiskLimitsSnapshot
    config_hash: NonEmptyStr
    timestamp: UtcDatetime

    @field_validator("signal_id", "intent_id")
    @classmethod
    def _normalize_optional_ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("rationale")
    @classmethod
    def _strip_rationale(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _validate_risk_decision_invariants(self) -> Self:
        if self.signal_id is None and self.intent_id is None:
            raise ValueError("RiskDecision must reference at least one of signal_id or intent_id.")

        match self.status:
            case RiskDecisionStatus.APPROVED:
                if self.approved_quantity <= Decimal("0"):
                    raise ValueError("APPROVED RiskDecision requires approved_quantity > 0.")
                if self.reason_codes:
                    raise ValueError(
                        "APPROVED RiskDecision must not contain rejection reason_codes."
                    )
                if not self.limits_snapshot.trading_enabled and not self.is_reduce_only:
                    raise ValueError(
                        "Cannot APPROVE non-reduce-only RiskDecision while trading_enabled=False."
                    )
                if self.limits_snapshot.kill_switch_engaged and not self.is_reduce_only:
                    raise ValueError(
                        "Cannot APPROVE non-reduce-only RiskDecision while "
                        "kill_switch_engaged=True."
                    )
            case RiskDecisionStatus.REJECTED:
                if self.approved_quantity != Decimal("0"):
                    raise ValueError("REJECTED RiskDecision must have approved_quantity == 0.")
                if not self.reason_codes:
                    raise ValueError(
                        "REJECTED RiskDecision must include at least one RiskRejectionCode."
                    )
            case _ as unreachable:
                assert_never(unreachable)

        return self

    @property
    def is_approved(self) -> bool:
        """Return True iff risk engine explicitly approved execution."""
        return self.status is RiskDecisionStatus.APPROVED

    def require_approved(self) -> Self:
        """Raise `RiskVetoError` if this decision is not `APPROVED`."""
        if not self.is_approved:
            codes = ", ".join(code.value for code in self.reason_codes)
            raise RiskVetoError(
                f"Order blocked by RiskDecision {self.decision_id} for {self.symbol}: [{codes}]"
            )
        return self
