"""Minimal immutable domain audit events for decision and execution traceability."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from tradingbot.domain.orders import ExecutionReport, OrderIntent
from tradingbot.domain.primitives import NonEmptyStr, UtcDatetime, new_domain_id
from tradingbot.domain.risk import RiskDecision
from tradingbot.domain.signals import Signal


class DomainEvent(BaseModel):
    """Base envelope for traceable, immutable domain audit events."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: NonEmptyStr = Field(default_factory=new_domain_id)
    occurred_at: UtcDatetime
    config_hash: NonEmptyStr
    correlation_id: NonEmptyStr | None = None


class SignalGeneratedEvent(DomainEvent):
    """Recorded when a strategy emits a `Signal` proposal."""

    event_type: Literal["signal_generated"] = "signal_generated"
    signal: Signal


class OrderIntentCreatedEvent(DomainEvent):
    """Recorded when an `OrderIntent` is constructed prior to risk evaluation."""

    event_type: Literal["order_intent_created"] = "order_intent_created"
    intent: OrderIntent


class RiskDecisionRecordedEvent(DomainEvent):
    """Recorded whenever the standalone risk engine approves or vetoes an intent/signal."""

    event_type: Literal["risk_decision_recorded"] = "risk_decision_recorded"
    decision: RiskDecision


class ExecutionUpdatedEvent(DomainEvent):
    """Recorded whenever an order's execution state changes."""

    event_type: Literal["execution_updated"] = "execution_updated"
    report: ExecutionReport


class KillSwitchTriggeredEvent(DomainEvent):
    """Recorded when the portfolio risk kill switch engages."""

    event_type: Literal["kill_switch_triggered"] = "kill_switch_triggered"
    reason: NonEmptyStr
    triggered_by: NonEmptyStr


TradingDomainEvent = Annotated[
    SignalGeneratedEvent
    | OrderIntentCreatedEvent
    | RiskDecisionRecordedEvent
    | ExecutionUpdatedEvent
    | KillSwitchTriggeredEvent,
    Field(discriminator="event_type"),
]
