"""Minimal, exchange-independent structural `Protocol` contracts for downstream stages."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from tradingbot.domain.enums import Timeframe
from tradingbot.domain.events import DomainEvent
from tradingbot.domain.market import Candle, MarketSnapshot
from tradingbot.domain.orders import ExecutionReport, OrderIntent
from tradingbot.domain.positions import Position
from tradingbot.domain.risk import RiskDecision
from tradingbot.domain.signals import Signal


@runtime_checkable
class Clock(Protocol):
    """Deterministic or wall-clock UTC time provider."""

    def now(self) -> datetime:
        """Return the current timezone-aware UTC datetime."""


@runtime_checkable
class MarketDataProvider(Protocol):
    """Read-only market candle source (historical files, backtest feeds, or exchange feeds)."""

    def fetch_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> Sequence[Candle]:
        """Return normalized `Candle` records within `[start, end)`."""


@runtime_checkable
class Strategy(Protocol):
    """Pure or isolated strategy contract.

    Architectural boundary: consumes an immutable `MarketSnapshot` and returns a `Signal`
    proposal or `None`. Never receives execution adapters or portfolio mutators.
    """

    @property
    def strategy_id(self) -> str:
        """Unique strategy identifier."""

    @property
    def strategy_version(self) -> str:
        """Semantic version of strategy hypothesis rules."""

    def evaluate(self, snapshot: MarketSnapshot) -> Signal | None:
        """Evaluate completed-bar market context and return an optional `Signal` proposal."""


@runtime_checkable
class RiskEngine(Protocol):
    """Standalone risk evaluation gate with mandatory veto power."""

    def evaluate_intent(
        self,
        intent: OrderIntent,
        snapshot: MarketSnapshot,
        open_positions: Sequence[Position],
    ) -> RiskDecision:
        """Validate `intent` against risk budgets, stops, data quality, and portfolio limits."""

    def is_kill_switch_engaged(self) -> bool:
        """Return True when opening new risk is halted by the kill switch."""


@runtime_checkable
class ExecutionAdapter(Protocol):
    """Order execution boundary (simulated backtest, paper broker, or sandbox exchange).

    Notice that `submit_order` requires an explicit `RiskDecision` alongside `OrderIntent`
    so unapproved intents cannot be submitted through the contract.
    """

    def submit_order(
        self,
        intent: OrderIntent,
        risk_decision: RiskDecision,
    ) -> ExecutionReport:
        """Submit a risk-approved `OrderIntent` and return the resulting `ExecutionReport`."""

    def cancel_order(self, order_id: str, symbol: str) -> ExecutionReport:
        """Cancel an open order and return its updated `ExecutionReport`."""

    def fetch_order(self, order_id: str, symbol: str) -> ExecutionReport:
        """Reconcile and return the latest `ExecutionReport` for `order_id`."""


@runtime_checkable
class CandleRepository(Protocol):
    """Persistence boundary for normalized market candles."""

    def save_candles(self, candles: Sequence[Candle]) -> int:
        """Persist candles idempotently and return count written."""

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> Sequence[Candle]:
        """Load ordered candles for `symbol` and `timeframe` within `[start, end)`."""


@runtime_checkable
class OrderRepository(Protocol):
    """Persistence boundary for order intents, execution reports, and positions."""

    def save_intent(self, intent: OrderIntent) -> None:
        """Persist `OrderIntent` prior to execution submission."""

    def save_execution_report(self, report: ExecutionReport) -> None:
        """Persist an `ExecutionReport` state update."""

    def get_open_positions(self) -> Sequence[Position]:
        """Return all currently open or closing positions."""


@runtime_checkable
class AuditEventRepository(Protocol):
    """Append-only persistence boundary for traceable domain events."""

    def append_event(self, event: DomainEvent) -> None:
        """Persist an immutable `DomainEvent` record."""
