# Domain Architecture & Contract Specification (Stage 1)

## 1. Architectural Layering & Dependency Rule

`tradingbot.domain` is the **innermost layer** of the trading system.

```text
                ┌──────────────────────────────────────────┐
                │  Future Orchestration / Backtest / Paper │
                └──────┬─────────────┬──────────────┬──────┘
                       │             │              │
        ┌──────────────▼───┐   ┌─────▼──────┐  ┌────▼─────────────┐
        │   strategies/    │   │   risk/    │  │   execution/     │
        │  (Stage 5 pure   │   │ (Stage 7   │  │ (Stage 10–11     │
        │   evaluators)    │   │  veto gate)│  │  sandbox/paper)  │
        └──────────────┬───┘   └─────┬──────┘  └────┬─────────────┘
                       │             │              │
                       └─────────────┼──────────────┘
                                     ▼
                    ┌────────────────────────────────┐
                    │       tradingbot.domain        │
                    │  (Models, Enums, Exceptions,   │
                    │   Events, Structural Protocols)│
                    └────────────────────────────────┘
                      Imports ONLY Python stdlib +
                      Pydantic v2 (AST-verified in CI)
```

### Hard Dependency Rules
1. **`tradingbot.domain` never imports `tradingbot.config`, `tradingbot.logging`, database drivers, HTTP clients, or exchange SDKs (`ccxt`, etc.).** This boundary is enforced automatically by AST inspection in `tests/unit/test_bootstrap_smoke.py`.
2. **Inside `tradingbot.domain`, dependencies form a strict acyclic DAG**:
   - `exceptions.py` $\leftarrow$ `enums.py` $\leftarrow$ `primitives.py` $\leftarrow$ `{market.py, signals.py, orders.py, positions.py, risk.py}` $\leftarrow$ `events.py` $\leftarrow$ `interfaces.py`.
3. **Strategies cannot access execution or mutate state**: The `Strategy` protocol accepts an immutable `MarketSnapshot` and returns `Signal | None`. It has no reference to `ExecutionAdapter`, `OrderRepository`, or mutable `Position` objects.

---

## 2. Core Domain Model Responsibilities

| Model | Module | Responsibility |
| :--- | :--- | :--- |
| `Candle` | `domain.market` | Normalized OHLCV bar over `[open_time, close_time)` with explicit `is_closed` status and source provenance (`EXCHANGE`, `HISTORICAL_FILE`, `SYNTHETIC`). |
| `DataFreshness` | `domain.market` | Snapshot staleness telemetry (`as_of`, `latest_bar_time`, `age_seconds`, `max_allowed_staleness_seconds`, `is_stale`). |
| `MarketSnapshot` | `domain.market` | Immutable decision context bundling ordered `Candle`s, `DataQualityStatus`, `DataFreshness`, `Regime`, and read-only `Decimal` indicator features. |
| `Regime` | `domain.enums` | Standardized market state enum (`UPTREND`, `DOWNTREND`, `RANGE`, `EXPANSION`, `HIGH_VOLATILITY`, `UNKNOWN`). |
| `Signal` | `domain.signals` | Strategy directional hypothesis (`LONG`, `SHORT`, `FLAT`), mandatory entry-time stop for directional proposals, optional target/score, rationale, expiry, and feature snapshot. |
| `OrderIntent` | `domain.orders` | Proposed portfolio order action (`OPEN`, `REDUCE`, `CLOSE`), side (`BUY`/`SELL`), type (`MARKET`/`LIMIT`), quantity, `reduce_only` flag, and `idempotency_key`. Never executes orders. |
| `Position` | `domain.positions` | Spot-first portfolio position state (`OPEN`, `CLOSING`, `CLOSED`) tracking quantity, average entry, active stop/target, realized/unrealized PnL, and strategy attribution. |
| `RiskLimitsSnapshot` | `domain.risk` | Point-in-time capture of equity, open risk, realized loss ratios, drawdown, position counts, `trading_enabled`, and `kill_switch_engaged`. |
| `RiskDecision` | `domain.risk` | Auditable `APPROVED` or `REJECTED` verdict binding `approved_quantity`, `RiskRejectionCode`s, `limits_snapshot`, and `config_hash`. |
| `ExecutionReport` & `OrderFill` | `domain.orders` | Reconciled order lifecycle status (`CREATED` $\rightarrow$ `SUBMITTED`/`OPEN` $\rightarrow$ `PARTIALLY_FILLED`/`FILLED`/`CANCELED`/`REJECTED`/`EXPIRED`), conserving `filled_quantity + remaining_quantity == ordered_quantity`. |

---

## 3. Timestamp & Completed-Candle Conventions

1. **UTC-Only Representation**:
   - Every timestamp field uses `UtcDatetime`, which **rejects naive datetimes** (`tzinfo is None`) and offset-less ISO-8601 strings rather than guessing local host time, normalizing any explicit offset to `datetime.UTC`.
2. **Half-Open Bar Interval `[open_time, close_time)`**:
   - `open_time` is the exact inclusive bar opening instant in UTC (e.g., `2026-01-15T12:00:00Z`).
   - `close_time` is the exact exclusive bar boundary end in UTC (`open_time + timeframe.duration`, e.g., `2026-01-15T12:05:00Z` for a `5m` bar).
   - Stage 2 exchange/file normalizers must map vendor-specific inclusive end timestamps (such as `12:04:59.999Z`) to canonical `open_time + timeframe.duration` before constructing `Candle`.
3. **Incomplete-Candle & Look-Ahead Safeguards**:
   - `Candle.is_closed` has no default value—callers must declare bar completion explicitly.
   - `MarketSnapshot` validates that closed candles satisfy `close_time <= snapshot.timestamp` (blocking future data leakage) and allows at most one forming candle at the tail (`candles[-1]`).
   - `MarketSnapshot.completed_candles` filters out any incomplete tail bar, and `MarketSnapshot.require_decision_ready()` raises `IncompleteCandleError` or `StaleMarketDataError` if `candles` is empty, the tail bar is unclosed, `freshness.is_stale` is `True`, or `quality != DataQualityStatus.OK`.

---

## 4. Financial Value & Immutability Conventions

1. **Precision-Safe `Decimal` Arithmetic**:
   - All prices, quantities, volumes, fees, PnL values, risk ratios, scores, and indicator features use `ExactDecimal` (`PositiveDecimal` / `NonNegativeDecimal`).
   - Booleans, `NaN`, and `Infinity` are rejected; floats are converted via `Decimal(str(value))` to prevent IEEE-754 binary expansion; JSON serialization emits exact decimal strings.
2. **Deep Immutability**:
   - Every Pydantic domain model sets `ConfigDict(frozen=True, extra="forbid")`.
   - Sequences use `tuple[..., ...]`; feature dictionaries use `FrozenDecimalMap` backed by `types.MappingProxyType` so in-place item mutation (`snapshot.features["x"] = ...`) raises `TypeError` at runtime as well as failing static `mypy` checks.

---

## 5. Signal vs. OrderIntent & Mandatory Risk Approval Flow

```text
MarketSnapshot ──► Strategy.evaluate() ──► Signal (directional hypothesis + proposed_stop)
                                              │
                                              ▼ (Signal scoring / arbitration — Stage 6)
                                         OrderIntent (desired action, side, qty, idempotency_key)
                                              │
                                              ▼
                                 RiskEngine.evaluate_intent()
                                              │
                              ┌───────────────┴───────────────┐
                              ▼                               ▼
                 RiskDecision(REJECTED, codes)   RiskDecision(APPROVED, approved_qty)
                    (Logged via AuditEvent;                   │
                     RiskVetoError if passed                  ▼
                     to ExecutionAdapter)        ExecutionAdapter.submit_order(intent, decision)
                                                              │
                                                              ▼
                                                       ExecutionReport
```

- **`Signal` vs. `OrderIntent`**:
  - A `Signal` expresses *market research intent* (`LONG`/`SHORT`/`FLAT`, `proposed_entry`, `proposed_stop`, `rationale`, `regime`) without knowing account equity, existing position size, or lot precision.
  - An `OrderIntent` expresses a concrete *proposed order action* (`OPEN`/`REDUCE`/`CLOSE`, `BUY`/`SELL`, `MARKET`/`LIMIT`, `quantity`, `idempotency_key`), persisted before submission for timeout-safe reconciliation.
- **Stop Invariant Distinction (`Signal` vs. `Position`)**:
  - At signal generation time (`Signal`), `LONG` requires `proposed_stop < proposed_entry` (and `SHORT` requires `proposed_stop > proposed_entry`).
  - On an active open `Position`, `stop_price` is permitted to cross above `average_entry_price` so trailing stops can lock in unrealized profit in Stage 7/8.
- **Kill-Switch Reduce-Only Policy**:
  - `RiskDecision` forbids `APPROVED` when `kill_switch_engaged=True` or `trading_enabled=False` **unless** `is_reduce_only=True`, codifying Section 5's rule that halting new risk must still allow controlled position-reducing exits.

---

## 6. Domain Events Approach

`domain/events.py` defines minimal, immutable Pydantic audit records (`SignalGeneratedEvent`, `OrderIntentCreatedEvent`, `RiskDecisionRecordedEvent`, `ExecutionUpdatedEvent`, `KillSwitchTriggeredEvent`) unified under the discriminated union `TradingDomainEvent` (`discriminator="event_type"`).
- **Why**: Satisfies Master Spec Section 3 (*"Every decision should be traceable to source data, config version, strategy version, and event log"*) with zero pub/sub or message-broker complexity. Events serialize directly to JSON lines or database rows via `AuditEventRepository`.

---

## 7. Key Architectural Decisions & Open Questions for Later Stages

### Recorded Decisions (Stage 1)
- **ADR-001 (Spot-First Position Enforcement)**: `Position` defaults to `InstrumentType.SPOT` and rejects `PositionSide.SHORT` on spot instruments so accidental margin/derivative assumptions fail immediately during MVP stages.
- **ADR-002 (Compile-Time + Runtime Risk Gate on `ExecutionAdapter`)**: `ExecutionAdapter.submit_order(intent, risk_decision)` requires `RiskDecision` in its signature, and `risk_decision.require_approved()` raises `RiskVetoError` if a `REJECTED` decision is passed.
- **ADR-003 (Synchronous Structural Protocols)**: Stage 1 interfaces use minimal synchronous `typing.Protocol` definitions so backtesting (Stage 8), unit tests, and repository adapters remain deterministic without forcing `async/await` across pure domain/research layers.

### Unresolved Decisions Deferred to Upcoming Stages
1. **Stage 2 Historical Storage Format**: Choose primary on-disk format (`Parquet` vs. `CSV`) for `MarketDataProvider` / `CandleRepository` implementations (note: `Parquet` requires `pyarrow` wheel verification on target Python versions, whereas `CSV` needs zero C++ dependencies).
2. **Stage 2 Target Exchange Identifier**: Select the single MVP spot exchange so symbol/tick/lot metadata rules can be documented accurately before Stage 7/10.
