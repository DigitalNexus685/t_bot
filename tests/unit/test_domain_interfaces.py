"""Unit tests verifying usability and structural typing of Stage 1 Protocol interfaces."""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from tradingbot.domain import (
    AuditEventRepository,
    Candle,
    CandleRepository,
    Clock,
    DataFreshness,
    DataQualityStatus,
    DomainEvent,
    EntryType,
    ExecutionAdapter,
    ExecutionReport,
    MarketDataProvider,
    MarketSnapshot,
    OrderIntent,
    OrderIntentAction,
    OrderRepository,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    Regime,
    RiskDecision,
    RiskDecisionRecordedEvent,
    RiskDecisionStatus,
    RiskEngine,
    RiskLimitsSnapshot,
    RiskRejectionCode,
    RiskVetoError,
    Signal,
    SignalSide,
    Strategy,
    Timeframe,
)


class _FixedUtcClock:
    def __init__(self, fixed: datetime) -> None:
        self._fixed = fixed

    def now(self) -> datetime:
        return self._fixed


class _InMemoryCandleStore:
    def __init__(self) -> None:
        self._candles: list[Candle] = []

    def save_candles(self, candles: Sequence[Candle]) -> int:
        self._candles.extend(candles)
        return len(candles)

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> Sequence[Candle]:
        return [
            c
            for c in self._candles
            if c.symbol == symbol and c.timeframe is timeframe and start <= c.open_time < end
        ]

    def fetch_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> Sequence[Candle]:
        return self.get_candles(symbol, timeframe, start, end)


class _StubStrategy:
    @property
    def strategy_id(self) -> str:
        return "stub_strategy"

    @property
    def strategy_version(self) -> str:
        return "0.1.0"

    def evaluate(self, snapshot: MarketSnapshot) -> Signal | None:
        snapshot.require_decision_ready()
        last_close = snapshot.completed_candles[-1].close
        return Signal(
            strategy_id=self.strategy_id,
            strategy_version=self.strategy_version,
            symbol=snapshot.symbol,
            timeframe=snapshot.timeframe,
            timestamp=snapshot.timestamp,
            side=SignalSide.LONG,
            entry_type=EntryType.MARKET,
            proposed_entry=last_close,
            proposed_stop=last_close - Decimal("500"),
            rationale="Deterministic stub signal from closed bar",
            regime=snapshot.regime,
            source_candle_close_time=snapshot.completed_candles[-1].close_time,
        )


class _StubRiskEngine:
    def __init__(self, *, approve: bool) -> None:
        self._approve = approve

    def is_kill_switch_engaged(self) -> bool:
        return not self._approve

    def evaluate_intent(
        self,
        intent: OrderIntent,
        snapshot: MarketSnapshot,
        open_positions: Sequence[Position],
    ) -> RiskDecision:
        limits = RiskLimitsSnapshot(
            equity=Decimal("10000"),
            risk_fraction=Decimal("0.005"),
            max_total_open_risk=Decimal("0.02"),
            current_open_risk=Decimal("0"),
            open_positions_count=len(open_positions),
            max_positions=3,
            kill_switch_engaged=not self._approve,
        )
        if self._approve:
            return RiskDecision(
                intent_id=intent.intent_id,
                signal_id=intent.signal_id,
                symbol=intent.symbol,
                status=RiskDecisionStatus.APPROVED,
                approved_quantity=intent.quantity,
                limits_snapshot=limits,
                config_hash="f" * 64,
                timestamp=snapshot.timestamp,
            )
        return RiskDecision(
            intent_id=intent.intent_id,
            signal_id=intent.signal_id,
            symbol=intent.symbol,
            status=RiskDecisionStatus.REJECTED,
            approved_quantity=Decimal("0"),
            reason_codes=(RiskRejectionCode.KILL_SWITCH_ACTIVE,),
            limits_snapshot=limits,
            config_hash="f" * 64,
            timestamp=snapshot.timestamp,
        )


class _StubPaperAdapter:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._reports: dict[str, ExecutionReport] = {}

    def submit_order(
        self,
        intent: OrderIntent,
        risk_decision: RiskDecision,
    ) -> ExecutionReport:
        risk_decision.require_approved()
        report = ExecutionReport(
            order_id=f"paper_{intent.intent_id}",
            intent_id=intent.intent_id,
            idempotency_key=intent.idempotency_key,
            symbol=intent.symbol,
            side=intent.side,
            order_type=intent.order_type,
            status=OrderStatus.SUBMITTED,
            ordered_quantity=risk_decision.approved_quantity,
            filled_quantity=Decimal("0"),
            remaining_quantity=risk_decision.approved_quantity,
            timestamp=self._clock.now(),
        )
        self._reports[report.order_id] = report
        return report

    def cancel_order(self, order_id: str, symbol: str) -> ExecutionReport:
        existing = self._reports[order_id]
        assert existing.symbol == symbol
        canceled = ExecutionReport(
            order_id=existing.order_id,
            intent_id=existing.intent_id,
            idempotency_key=existing.idempotency_key,
            symbol=existing.symbol,
            side=existing.side,
            order_type=existing.order_type,
            status=OrderStatus.CANCELED,
            ordered_quantity=existing.ordered_quantity,
            filled_quantity=existing.filled_quantity,
            remaining_quantity=existing.remaining_quantity,
            timestamp=self._clock.now(),
        )
        self._reports[order_id] = canceled
        return canceled

    def fetch_order(self, order_id: str, symbol: str) -> ExecutionReport:
        report = self._reports[order_id]
        assert report.symbol == symbol
        return report


class _StubOrderAndAuditStore:
    def __init__(self) -> None:
        self.intents: list[OrderIntent] = []
        self.reports: list[ExecutionReport] = []
        self.events: list[DomainEvent] = []

    def save_intent(self, intent: OrderIntent) -> None:
        self.intents.append(intent)

    def save_execution_report(self, report: ExecutionReport) -> None:
        self.reports.append(report)

    def get_open_positions(self) -> Sequence[Position]:
        return ()

    def append_event(self, event: DomainEvent) -> None:
        self.events.append(event)


def test_protocols_work_end_to_end_and_enforce_risk_gate() -> None:
    t0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    t1 = datetime(2026, 6, 1, 12, 5, tzinfo=UTC)

    clock: Clock = _FixedUtcClock(t1)
    candle_store = _InMemoryCandleStore()
    provider: MarketDataProvider = candle_store
    candle_repo: CandleRepository = candle_store
    strategy: Strategy = _StubStrategy()
    approving_risk: RiskEngine = _StubRiskEngine(approve=True)
    rejecting_risk: RiskEngine = _StubRiskEngine(approve=False)
    adapter: ExecutionAdapter = _StubPaperAdapter(clock)
    store = _StubOrderAndAuditStore()
    order_repo: OrderRepository = store
    audit_repo: AuditEventRepository = store

    assert isinstance(clock, Clock)
    assert isinstance(provider, MarketDataProvider)
    assert isinstance(candle_repo, CandleRepository)
    assert isinstance(strategy, Strategy)
    assert isinstance(approving_risk, RiskEngine)
    assert isinstance(adapter, ExecutionAdapter)
    assert isinstance(order_repo, OrderRepository)
    assert isinstance(audit_repo, AuditEventRepository)

    candle = Candle(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        open_time=t0,
        close_time=t1,
        open=Decimal("50000"),
        high=Decimal("50200"),
        low=Decimal("49900"),
        close=Decimal("50100"),
        volume=Decimal("12.5"),
        is_closed=True,
    )
    assert candle_repo.save_candles([candle]) == 1
    loaded = provider.fetch_candles("BTC/USDT", Timeframe.M5, t0, t1)
    assert len(loaded) == 1

    snapshot = MarketSnapshot(
        symbol="BTC/USDT",
        timeframe=Timeframe.M5,
        timestamp=t1,
        candles=tuple(loaded),
        quality=DataQualityStatus.OK,
        freshness=DataFreshness(
            as_of=t1,
            latest_bar_time=t1,
            age_seconds=Decimal("0"),
            max_allowed_staleness_seconds=Decimal("30"),
            is_stale=False,
        ),
        regime=Regime.UPTREND,
    )

    signal = strategy.evaluate(snapshot)
    assert signal is not None

    intent = OrderIntent(
        intent_id="int_1",
        signal_id=signal.signal_id,
        symbol=signal.symbol,
        action=OrderIntentAction.OPEN,
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        idempotency_key="idem_proto_1",
        timestamp=clock.now(),
    )
    order_repo.save_intent(intent)

    # Rejected risk decision cannot be submitted to adapter
    veto = rejecting_risk.evaluate_intent(intent, snapshot, order_repo.get_open_positions())
    audit_repo.append_event(
        RiskDecisionRecordedEvent(
            occurred_at=clock.now(),
            config_hash="f" * 64,
            decision=veto,
        )
    )
    with pytest.raises(RiskVetoError, match="KILL_SWITCH_ACTIVE"):
        adapter.submit_order(intent, veto)

    # Approved risk decision proceeds cleanly
    approval = approving_risk.evaluate_intent(intent, snapshot, order_repo.get_open_positions())
    submitted = adapter.submit_order(intent, approval)
    order_repo.save_execution_report(submitted)
    assert adapter.fetch_order(submitted.order_id, "BTC/USDT").status is OrderStatus.SUBMITTED

    canceled = adapter.cancel_order(submitted.order_id, "BTC/USDT")
    assert canceled.status is OrderStatus.CANCELED
    assert len(store.events) == 1
