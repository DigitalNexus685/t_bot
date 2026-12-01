"""Unit tests for Position, RiskDecision, RiskLimitsSnapshot, and DomainEvents."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from tradingbot.domain import (
    EntryType,
    ExecutionReport,
    ExecutionUpdatedEvent,
    InstrumentType,
    KillSwitchTriggeredEvent,
    OrderIntent,
    OrderIntentAction,
    OrderIntentCreatedEvent,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    PositionSide,
    PositionStatus,
    Regime,
    RiskDecision,
    RiskDecisionRecordedEvent,
    RiskDecisionStatus,
    RiskLimitsSnapshot,
    RiskRejectionCode,
    RiskVetoError,
    Signal,
    SignalGeneratedEvent,
    SignalSide,
    Timeframe,
    TradingDomainEvent,
)

_T0: datetime = datetime(2026, 4, 1, 9, 0, tzinfo=UTC)
_T1: datetime = datetime(2026, 4, 1, 10, 0, tzinfo=UTC)


def _sample_limits(
    *,
    kill_switch_engaged: bool = False,
    trading_enabled: bool = True,
) -> RiskLimitsSnapshot:
    return RiskLimitsSnapshot(
        equity=Decimal("10000"),
        risk_fraction=Decimal("0.005"),
        max_total_open_risk=Decimal("0.02"),
        current_open_risk=Decimal("0.005"),
        daily_realized_loss_fraction=Decimal("0.002"),
        weekly_realized_loss_fraction=Decimal("0.005"),
        current_drawdown_fraction=Decimal("0.01"),
        open_positions_count=1,
        max_positions=3,
        kill_switch_engaged=kill_switch_engaged,
        trading_enabled=trading_enabled,
    )


def test_spot_position_lifecycle_and_trailed_stop_support() -> None:
    open_pos = Position(
        position_id="pos_01",
        symbol="BTC/USDT",
        instrument_type=InstrumentType.SPOT,
        side=PositionSide.LONG,
        status=PositionStatus.OPEN,
        quantity=Decimal("0.15"),
        average_entry_price=Decimal("58000"),
        # Trailed above entry after price rallied — valid for an active Position
        stop_price=Decimal("59500"),
        target_price=Decimal("64000"),
        unrealized_pnl=Decimal("300"),
        strategy_id="trend_breakout",
        opened_at=_T0,
        updated_at=_T1,
    )
    assert Position.model_validate_json(open_pos.model_dump_json()) == open_pos

    closed_pos = Position(
        position_id="pos_01",
        symbol="BTC/USDT",
        side=PositionSide.LONG,
        status=PositionStatus.CLOSED,
        quantity=Decimal("0"),
        average_entry_price=Decimal("58000"),
        unrealized_pnl=Decimal("0"),
        realized_pnl=Decimal("420.50"),
        strategy_id="trend_breakout",
        opened_at=_T0,
        closed_at=_T1,
        updated_at=_T1,
    )
    assert closed_pos.status is PositionStatus.CLOSED


@pytest.mark.parametrize(
    ("overrides", "error_pattern"),
    [
        # Spot short position prohibited
        ({"side": PositionSide.SHORT}, "SHORT positions are prohibited on SPOT"),
        # OPEN with 0 quantity
        ({"status": PositionStatus.OPEN, "quantity": Decimal("0")}, "requires quantity > 0"),
        # OPEN with closed_at set
        ({"status": PositionStatus.OPEN, "closed_at": _T1}, "must have closed_at=None"),
        # CLOSED with non-zero quantity
        (
            {"status": PositionStatus.CLOSED, "quantity": Decimal("0.1"), "closed_at": _T1},
            "CLOSED position must have quantity == 0",
        ),
        # CLOSED without closed_at
        (
            {"status": PositionStatus.CLOSED, "quantity": Decimal("0"), "closed_at": None},
            "CLOSED position requires closed_at",
        ),
        # CLOSED with residual unrealized_pnl
        (
            {
                "status": PositionStatus.CLOSED,
                "quantity": Decimal("0"),
                "closed_at": _T1,
                "unrealized_pnl": Decimal("12.5"),
            },
            "cannot carry non-zero unrealized_pnl",
        ),
        # Temporal ordering violations
        ({"opened_at": _T1, "updated_at": _T0}, "updated_at .* cannot precede opened_at"),
        (
            {
                "status": PositionStatus.CLOSED,
                "quantity": Decimal("0"),
                "opened_at": _T1,
                "closed_at": _T0,
                "updated_at": _T1,
            },
            "closed_at cannot precede opened_at",
        ),
        (
            {
                "status": PositionStatus.CLOSED,
                "quantity": Decimal("0"),
                "opened_at": _T0,
                "closed_at": _T1 + timedelta(minutes=5),
                "updated_at": _T1,
            },
            "updated_at cannot precede closed_at",
        ),
    ],
)
def test_position_rejects_invalid_states(
    overrides: dict[str, Any],
    error_pattern: str,
) -> None:
    base: dict[str, Any] = {
        "symbol": "BTC/USDT",
        "side": PositionSide.LONG,
        "status": PositionStatus.OPEN,
        "quantity": Decimal("0.2"),
        "average_entry_price": Decimal("50000"),
        "strategy_id": "trend_breakout",
        "opened_at": _T0,
        "updated_at": _T1,
    }
    base.update(overrides)
    with pytest.raises(ValidationError, match=error_pattern):
        Position(**base)


def test_risk_decision_approval_rejection_and_reduce_only_kill_switch_policy() -> None:
    approved = RiskDecision(
        decision_id="rd_01",
        signal_id="sig_01",
        intent_id="intent_01",
        symbol="BTC/USDT",
        status=RiskDecisionStatus.APPROVED,
        approved_quantity=Decimal("0.04"),
        rationale="  Within 0.5% risk budget  ",
        limits_snapshot=_sample_limits(),
        config_hash="a" * 64,
        timestamp=_T1,
    )
    assert approved.is_approved is True
    assert approved.rationale == "Within 0.5% risk budget"
    assert approved.require_approved() is approved

    # Reduce-only exit remains approvable even when kill switch is engaged
    emergency_reduce = RiskDecision(
        intent_id="intent_flatten_01",
        symbol="BTC/USDT",
        status=RiskDecisionStatus.APPROVED,
        approved_quantity=Decimal("0.04"),
        is_reduce_only=True,
        rationale="Kill-switch reduce-only exit permitted",
        limits_snapshot=_sample_limits(kill_switch_engaged=True, trading_enabled=False),
        config_hash="a" * 64,
        timestamp=_T1,
    )
    assert emergency_reduce.is_approved is True

    rejected = RiskDecision(
        decision_id="rd_02",
        signal_id="sig_02",
        symbol="BTC/USDT",
        status=RiskDecisionStatus.REJECTED,
        approved_quantity=Decimal("0"),
        reason_codes=(
            RiskRejectionCode.DAILY_LOSS_LIMIT_REACHED,
            RiskRejectionCode.SPREAD_LIMIT_EXCEEDED,
        ),
        rationale="Daily loss limit breached",
        limits_snapshot=_sample_limits(),
        config_hash="a" * 64,
        timestamp=_T1,
    )
    assert rejected.is_approved is False
    with pytest.raises(RiskVetoError, match="DAILY_LOSS_LIMIT_REACHED"):
        rejected.require_approved()


@pytest.mark.parametrize(
    ("overrides", "error_pattern"),
    [
        # Missing both signal_id and intent_id
        ({"signal_id": "   ", "intent_id": None}, "at least one of signal_id or intent_id"),
        # APPROVED with 0 quantity
        (
            {"status": RiskDecisionStatus.APPROVED, "approved_quantity": Decimal("0")},
            "APPROVED RiskDecision requires approved_quantity > 0",
        ),
        # APPROVED with rejection codes attached
        (
            {
                "status": RiskDecisionStatus.APPROVED,
                "approved_quantity": Decimal("0.1"),
                "reason_codes": (RiskRejectionCode.REGIME_VETO,),
            },
            "must not contain rejection reason_codes",
        ),
        # APPROVED non-reduce-only while kill switch active
        (
            {
                "status": RiskDecisionStatus.APPROVED,
                "approved_quantity": Decimal("0.1"),
                "is_reduce_only": False,
                "limits_snapshot": _sample_limits(kill_switch_engaged=True),
            },
            "kill_switch_engaged=True",
        ),
        # APPROVED non-reduce-only while trading disabled
        (
            {
                "status": RiskDecisionStatus.APPROVED,
                "approved_quantity": Decimal("0.1"),
                "is_reduce_only": False,
                "limits_snapshot": _sample_limits(trading_enabled=False),
            },
            "trading_enabled=False",
        ),
        # REJECTED with non-zero approved_quantity
        (
            {
                "status": RiskDecisionStatus.REJECTED,
                "approved_quantity": Decimal("0.05"),
                "reason_codes": (RiskRejectionCode.REGIME_VETO,),
            },
            "REJECTED RiskDecision must have approved_quantity == 0",
        ),
        # REJECTED without reason_codes
        (
            {
                "status": RiskDecisionStatus.REJECTED,
                "approved_quantity": Decimal("0"),
                "reason_codes": (),
            },
            "at least one RiskRejectionCode",
        ),
    ],
)
def test_risk_decision_rejects_invalid_combinations(
    overrides: dict[str, Any],
    error_pattern: str,
) -> None:
    base: dict[str, Any] = {
        "signal_id": "sig_10",
        "symbol": "BTC/USDT",
        "status": RiskDecisionStatus.APPROVED,
        "approved_quantity": Decimal("0.1"),
        "limits_snapshot": _sample_limits(),
        "config_hash": "b" * 64,
        "timestamp": _T1,
    }
    base.update(overrides)
    with pytest.raises(ValidationError, match=error_pattern):
        RiskDecision(**base)


def test_domain_events_discriminated_union_serialization() -> None:
    adapter: TypeAdapter[TradingDomainEvent] = TypeAdapter(TradingDomainEvent)
    cfg_hash = "c" * 64

    sig = Signal(
        signal_id="sig_ev_1",
        strategy_id="mean_rev",
        symbol="ETH/USDT",
        timeframe=Timeframe.M15,
        timestamp=_T1,
        side=SignalSide.LONG,
        entry_type=EntryType.REVERSAL,
        proposed_entry=Decimal("3000"),
        proposed_stop=Decimal("2940"),
        rationale="Bollinger lower band reversal",
        regime=Regime.RANGE,
    )
    intent = OrderIntent(
        intent_id="int_ev_1",
        signal_id=sig.signal_id,
        symbol="ETH/USDT",
        action=OrderIntentAction.OPEN,
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=Decimal("0.5"),
        limit_price=Decimal("3000"),
        idempotency_key="idem_ev_1",
        timestamp=_T1,
    )
    decision = RiskDecision(
        decision_id="rd_ev_1",
        signal_id=sig.signal_id,
        intent_id=intent.intent_id,
        symbol="ETH/USDT",
        status=RiskDecisionStatus.APPROVED,
        approved_quantity=Decimal("0.5"),
        limits_snapshot=_sample_limits(),
        config_hash=cfg_hash,
        timestamp=_T1,
    )
    report = ExecutionReport(
        order_id="ord_ev_1",
        intent_id=intent.intent_id,
        idempotency_key=intent.idempotency_key,
        symbol="ETH/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        status=OrderStatus.SUBMITTED,
        ordered_quantity=Decimal("0.5"),
        filled_quantity=Decimal("0"),
        remaining_quantity=Decimal("0.5"),
        timestamp=_T1,
    )

    events: tuple[TradingDomainEvent, ...] = (
        SignalGeneratedEvent(occurred_at=_T1, config_hash=cfg_hash, signal=sig),
        OrderIntentCreatedEvent(occurred_at=_T1, config_hash=cfg_hash, intent=intent),
        RiskDecisionRecordedEvent(occurred_at=_T1, config_hash=cfg_hash, decision=decision),
        ExecutionUpdatedEvent(occurred_at=_T1, config_hash=cfg_hash, report=report),
        KillSwitchTriggeredEvent(
            occurred_at=_T1,
            config_hash=cfg_hash,
            reason="Max drawdown reached",
            triggered_by="risk_monitor",
        ),
    )

    for ev in events:
        encoded = adapter.dump_json(ev)
        decoded = adapter.validate_json(encoded)
        assert decoded == ev
