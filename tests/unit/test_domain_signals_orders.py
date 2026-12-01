"""Unit tests for Signal, OrderIntent, OrderFill, and ExecutionReport contracts."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.domain import (
    EntryType,
    ExecutionReport,
    OrderFill,
    OrderIntent,
    OrderIntentAction,
    OrderSide,
    OrderStatus,
    OrderType,
    Regime,
    Signal,
    SignalSide,
    Timeframe,
)

_TS: datetime = datetime(2026, 3, 10, 16, 0, tzinfo=UTC)


def test_valid_long_short_and_flat_signals_and_json_roundtrip() -> None:
    long_sig = Signal(
        signal_id="sig_long_01",
        strategy_id="trend_breakout",
        strategy_version="0.1.0",
        symbol="btc/usdt",
        timeframe=Timeframe.H1,
        timestamp=_TS,
        side=SignalSide.LONG,
        entry_type=EntryType.BREAKOUT,
        proposed_entry=Decimal("60000"),
        proposed_stop=Decimal("58800"),
        proposed_target=Decimal("63000"),
        score=Decimal("7.0"),
        rationale="20-bar Donchian high breakout aligned with H4 uptrend",
        features={"adx14": Decimal("31.2"), "ema20_50_spread": Decimal("410.5")},
        regime=Regime.UPTREND,
        expires_at=_TS + timedelta(hours=1),
        source_candle_close_time=_TS,
    )
    assert long_sig.symbol == "BTC/USDT"
    assert Signal.model_validate_json(long_sig.model_dump_json()) == long_sig

    short_sig = Signal(
        strategy_id="trend_pullback",
        symbol="ETH/USDT",
        timeframe=Timeframe.M15,
        timestamp=_TS,
        side=SignalSide.SHORT,
        entry_type=EntryType.LIMIT,
        proposed_entry=Decimal("3200"),
        proposed_stop=Decimal("3280"),
        proposed_target=Decimal("3000"),
        rationale="Pullback into EMA20 in downtrend",
        regime=Regime.DOWNTREND,
    )
    assert short_sig.signal_id

    flat_sig = Signal(
        strategy_id="regime_exit",
        symbol="BTC/USDT",
        timeframe=Timeframe.H1,
        timestamp=_TS,
        side=SignalSide.FLAT,
        entry_type=EntryType.NONE,
        rationale="Regime shifted to HIGH_VOLATILITY",
        regime=Regime.HIGH_VOLATILITY,
    )
    assert flat_sig.proposed_stop is None


@pytest.mark.parametrize(
    ("kwargs", "error_pattern"),
    [
        # LONG invalid cases
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.NONE,
                "proposed_stop": Decimal("58000"),
            },
            "LONG signal cannot use entry_type=NONE",
        ),
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.MARKET,
                "proposed_stop": None,
            },
            "LONG signal requires an explicit proposed_stop",
        ),
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.LIMIT,
                "proposed_entry": None,
                "proposed_stop": Decimal("58000"),
            },
            "requires proposed_entry",
        ),
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.BREAKOUT,
                "proposed_entry": Decimal("60000"),
                "proposed_stop": Decimal("60000"),
            },
            "proposed_stop .* strictly below proposed_entry",
        ),
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.BREAKOUT,
                "proposed_entry": Decimal("60000"),
                "proposed_stop": Decimal("59000"),
                "proposed_target": Decimal("59500"),
            },
            "proposed_target .* strictly above proposed_entry",
        ),
        # SHORT invalid cases
        (
            {
                "side": SignalSide.SHORT,
                "entry_type": EntryType.NONE,
                "proposed_stop": Decimal("61000"),
            },
            "SHORT signal cannot use entry_type=NONE",
        ),
        (
            {
                "side": SignalSide.SHORT,
                "entry_type": EntryType.MARKET,
                "proposed_stop": None,
            },
            "SHORT signal requires an explicit proposed_stop",
        ),
        (
            {
                "side": SignalSide.SHORT,
                "entry_type": EntryType.STOP,
                "proposed_entry": None,
                "proposed_stop": Decimal("61000"),
            },
            "requires proposed_entry",
        ),
        (
            {
                "side": SignalSide.SHORT,
                "entry_type": EntryType.PULLBACK,
                "proposed_entry": Decimal("60000"),
                "proposed_stop": Decimal("59900"),
            },
            "proposed_stop .* strictly above proposed_entry",
        ),
        (
            {
                "side": SignalSide.SHORT,
                "entry_type": EntryType.PULLBACK,
                "proposed_entry": Decimal("60000"),
                "proposed_stop": Decimal("61000"),
                "proposed_target": Decimal("60500"),
            },
            "proposed_target .* strictly below proposed_entry",
        ),
        # FLAT invalid cases
        (
            {"side": SignalSide.FLAT, "entry_type": EntryType.MARKET},
            "FLAT signal must use entry_type=NONE",
        ),
        (
            {
                "side": SignalSide.FLAT,
                "entry_type": EntryType.NONE,
                "proposed_stop": Decimal("55000"),
            },
            "FLAT signal must not specify",
        ),
        # Temporal / look-ahead invalid cases
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.MARKET,
                "proposed_stop": Decimal("58000"),
                "expires_at": _TS,
            },
            "expires_at .* strictly after timestamp",
        ),
        (
            {
                "side": SignalSide.LONG,
                "entry_type": EntryType.MARKET,
                "proposed_stop": Decimal("58000"),
                "source_candle_close_time": _TS + timedelta(minutes=5),
            },
            "Look-ahead violation",
        ),
    ],
)
def test_signal_rejects_violated_invariants(
    kwargs: dict[str, Any],
    error_pattern: str,
) -> None:
    base: dict[str, Any] = {
        "strategy_id": "test_strat",
        "symbol": "BTC/USDT",
        "timeframe": Timeframe.M5,
        "timestamp": _TS,
        "rationale": "Unit test hypothesis",
        "regime": Regime.UPTREND,
    }
    base.update(kwargs)
    with pytest.raises(ValidationError, match=error_pattern):
        Signal(**base)


def test_order_intent_valid_and_invalid_invariants() -> None:
    limit_open = OrderIntent(
        intent_id="intent_01",
        signal_id="sig_01",
        symbol="BTC/USDT",
        action=OrderIntentAction.OPEN,
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=Decimal("0.025"),
        limit_price=Decimal("59950.00"),
        reduce_only=False,
        idempotency_key="idem_btc_001",
        timestamp=_TS,
    )
    assert OrderIntent.model_validate_json(limit_open.model_dump_json()) == limit_open

    market_close = OrderIntent(
        signal_id="sig_exit_01",
        symbol="BTC/USDT",
        action=OrderIntentAction.CLOSE,
        side=OrderSide.SELL,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.025"),
        reduce_only=True,
        idempotency_key="idem_btc_close_001",
        timestamp=_TS,
    )
    assert market_close.reduce_only is True

    # LIMIT without limit_price
    with pytest.raises(ValidationError, match="LIMIT OrderIntent requires"):
        OrderIntent(
            signal_id="sig_01",
            symbol="BTC/USDT",
            action=OrderIntentAction.OPEN,
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=Decimal("0.01"),
            idempotency_key="idem_bad_1",
            timestamp=_TS,
        )

    # MARKET with limit_price
    with pytest.raises(ValidationError, match="MARKET OrderIntent must not"):
        OrderIntent(
            signal_id="sig_01",
            symbol="BTC/USDT",
            action=OrderIntentAction.OPEN,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.01"),
            limit_price=Decimal("60000"),
            idempotency_key="idem_bad_2",
            timestamp=_TS,
        )

    # OPEN with reduce_only=True
    with pytest.raises(ValidationError, match="action=OPEN cannot set reduce_only=True"):
        OrderIntent(
            signal_id="sig_01",
            symbol="BTC/USDT",
            action=OrderIntentAction.OPEN,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.01"),
            reduce_only=True,
            idempotency_key="idem_bad_3",
            timestamp=_TS,
        )


def test_execution_report_reconciliation_and_lifecycle_invariants() -> None:
    f1 = OrderFill(
        fill_id="f1",
        price=Decimal("60000"),
        quantity=Decimal("0.4"),
        fee=Decimal("0.24"),
        fee_asset="usdt",
        timestamp=_TS,
    )
    f2 = OrderFill(
        fill_id="f2",
        price=Decimal("60010"),
        quantity=Decimal("0.6"),
        fee=Decimal("0.36"),
        fee_asset="USDT",
        timestamp=_TS,
    )
    assert f1.fee_asset == "USDT"

    filled_report = ExecutionReport(
        order_id="ord_100",
        intent_id="intent_100",
        idempotency_key="idem_100",
        symbol="BTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        status=OrderStatus.FILLED,
        ordered_quantity=Decimal("1.0"),
        filled_quantity=Decimal("1.0"),
        remaining_quantity=Decimal("0"),
        average_fill_price=Decimal("60006"),
        fee_total=Decimal("0.60"),
        fee_asset="usdt",
        slippage_estimate=Decimal("0.0001"),
        fills=(f1, f2),
        exchange_order_id=" ex_999 ",
        timestamp=_TS,
    )
    assert filled_report.fee_asset == "USDT"
    assert filled_report.exchange_order_id == "ex_999"
    assert ExecutionReport.model_validate_json(filled_report.model_dump_json()) == filled_report

    # Partial fill report
    partial = ExecutionReport(
        order_id="ord_101",
        intent_id="intent_101",
        idempotency_key="idem_101",
        symbol="BTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        status=OrderStatus.PARTIALLY_FILLED,
        ordered_quantity=Decimal("1.0"),
        filled_quantity=Decimal("0.4"),
        remaining_quantity=Decimal("0.6"),
        average_fill_price=Decimal("60000"),
        fills=(f1,),
        timestamp=_TS,
    )
    assert partial.remaining_quantity == Decimal("0.6")

    # Canceled after partial fill
    canceled_partial = ExecutionReport(
        order_id="ord_102",
        intent_id="intent_102",
        idempotency_key="idem_102",
        symbol="BTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        status=OrderStatus.CANCELED,
        ordered_quantity=Decimal("1.0"),
        filled_quantity=Decimal("0.4"),
        remaining_quantity=Decimal("0.6"),
        average_fill_price=Decimal("60000"),
        timestamp=_TS,
    )
    assert canceled_partial.status is OrderStatus.CANCELED


@pytest.mark.parametrize(
    ("overrides", "error_pattern"),
    [
        # Quantity conservation broken
        (
            {
                "status": OrderStatus.PARTIALLY_FILLED,
                "filled_quantity": Decimal("0.5"),
                "remaining_quantity": Decimal("0.6"),
                "average_fill_price": Decimal("60000"),
            },
            "Quantity conservation failed",
        ),
        # Filled > 0 without average_fill_price
        (
            {
                "status": OrderStatus.FILLED,
                "filled_quantity": Decimal("1.0"),
                "remaining_quantity": Decimal("0"),
                "average_fill_price": None,
            },
            "requires average_fill_price",
        ),
        # Filled == 0 with average_fill_price
        (
            {
                "status": OrderStatus.OPEN,
                "filled_quantity": Decimal("0"),
                "remaining_quantity": Decimal("1.0"),
                "average_fill_price": Decimal("60000"),
            },
            "must not set average_fill_price",
        ),
        # Fee > 0 without fee_asset
        (
            {
                "status": OrderStatus.OPEN,
                "filled_quantity": Decimal("0"),
                "remaining_quantity": Decimal("1.0"),
                "fee_total": Decimal("0.1"),
                "fee_asset": "   ",
            },
            "requires fee_asset",
        ),
        # OPEN status with non-zero filled_quantity
        (
            {
                "status": OrderStatus.OPEN,
                "filled_quantity": Decimal("0.2"),
                "remaining_quantity": Decimal("0.8"),
                "average_fill_price": Decimal("60000"),
            },
            "Status OPEN requires filled_quantity == 0",
        ),
        # PARTIALLY_FILLED with 0 filled
        (
            {
                "status": OrderStatus.PARTIALLY_FILLED,
                "filled_quantity": Decimal("0"),
                "remaining_quantity": Decimal("1.0"),
            },
            "Status PARTIALLY_FILLED requires",
        ),
        # FILLED with remaining > 0
        (
            {
                "status": OrderStatus.FILLED,
                "filled_quantity": Decimal("0.8"),
                "remaining_quantity": Decimal("0.2"),
                "average_fill_price": Decimal("60000"),
            },
            "Status FILLED requires",
        ),
        # CANCELED when 100% filled
        (
            {
                "status": OrderStatus.CANCELED,
                "filled_quantity": Decimal("1.0"),
                "remaining_quantity": Decimal("0"),
                "average_fill_price": Decimal("60000"),
            },
            "Status CANCELED requires filled_quantity < ordered_quantity",
        ),
        # REJECTED with non-zero fill
        (
            {
                "status": OrderStatus.REJECTED,
                "filled_quantity": Decimal("0.1"),
                "remaining_quantity": Decimal("0.9"),
                "average_fill_price": Decimal("60000"),
            },
            "Status REJECTED requires filled_quantity == 0",
        ),
        # OrderFill slice sum mismatch
        (
            {
                "status": OrderStatus.PARTIALLY_FILLED,
                "filled_quantity": Decimal("0.5"),
                "remaining_quantity": Decimal("0.5"),
                "average_fill_price": Decimal("60000"),
                "fills": (
                    OrderFill(
                        fill_id="f1",
                        price=Decimal("60000"),
                        quantity=Decimal("0.3"),
                        timestamp=_TS,
                    ),
                ),
            },
            "Sum of OrderFill quantities",
        ),
    ],
)
def test_execution_report_rejects_inconsistent_states(
    overrides: dict[str, Any],
    error_pattern: str,
) -> None:
    base: dict[str, Any] = {
        "order_id": "ord_err",
        "intent_id": "intent_err",
        "idempotency_key": "idem_err",
        "symbol": "BTC/USDT",
        "side": OrderSide.BUY,
        "order_type": OrderType.LIMIT,
        "ordered_quantity": Decimal("1.0"),
        "timestamp": _TS,
    }
    base.update(overrides)
    with pytest.raises(ValidationError, match=error_pattern):
        ExecutionReport(**base)


def test_order_fill_requires_fee_asset_when_fee_nonzero() -> None:
    with pytest.raises(ValidationError, match="requires fee_asset"):
        OrderFill(
            fill_id="f_bad",
            price=Decimal("100"),
            quantity=Decimal("1"),
            fee=Decimal("0.05"),
            fee_asset=None,
            timestamp=_TS,
        )
