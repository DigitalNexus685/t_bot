# Architecture & Contract Specification (Stages 1-4)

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
1. **`tradingbot.domain` never imports `tradingbot.config`, `tradingbot.logging`, `tradingbot.data`, database drivers, HTTP clients, or exchange SDKs (`ccxt`, etc.).** This boundary is enforced automatically by AST inspection in `tests/unit/test_bootstrap_smoke.py`. The Stage 2 data layer (Section 8) sits outside the domain and may depend on it, never the reverse.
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
   - **Bounded digits (Stage 2.1)**: every parsed decimal must fit `DecimalLimits` (`DEFAULT_DECIMAL_LIMITS`: `DECIMAL(36, 18)` semantics, i.e. at most 18 integer digits and 18 decimal places on the *normalized* value, plus a 128-character/digit/exponent input cap checked first). Limits constrain digits, not magnitude, so there is no universal price or volume cap: `0.00000001` prices and `10**15` volumes pass, while `1e999999`, `1e-999999`, 19+ integer digits, and 19+ decimal places raise `DecimalBoundsError` (a `DomainValidationError` / `ValueError`). Trailing zeros are ignored for the limits and the original representation is preserved exactly; only `Decimal.as_tuple()` is inspected, so no rounding is involved. Messages never echo the offending input.
   - **No silent arithmetic rounding (Stage 2.1)**: the default `decimal` context rounds to 28 digits silently. Domain code that adds quantities uses `exact_add` / `exact_sum`, which run in a dedicated context (80 digits, inexact/overflow/underflow/invalid results raise) and bound-check the result; `ExecutionReport` quantity reconciliation uses them. The Stage 0 config decimals share the same bounds check.
   - Datasets may configure *narrower* `price_limits` / `volume_limits`, never wider than the domain ceiling.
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
1. ~~**Stage 2 Historical Storage Format**~~ — **Resolved in Stage 2**: local CSV (zero new dependencies). See Section 8. Parquet remains a possible later optimization behind the same access layer.
2. **Target Exchange Identifier**: Select the single MVP spot exchange so symbol/tick/lot metadata rules can be documented accurately before Stage 7/10. Stage 2 is exchange-independent and does not need this decision.

---

## 8. Market Data Engine (Stage 2)

Stage 2 adds `tradingbot.data`: a historical, exchange-independent, local-CSV pipeline. It performs **no network access, streaming, exchange connectivity, indicator, strategy, risk, or backtest logic**.

### 8.1 Layering and Dependency Graph

```text
config/datasets.yaml ─► data.config ─┐
                                      ▼
CSV file ─► data.csv_loader ─► data.validation ─► data.quality
                  │                                   ▲
                  ▼                                   │
          DatasetLoadResult ──► data.store (HistoricalCandleStore)
                                      │
                                      ▼
                       MarketSnapshot / Candle (tradingbot.domain)
```

- Module DAG inside `tradingbot.data`: `quality` $\leftarrow$ `exceptions` $\leftarrow$ `validation`; `config` $\leftarrow$ `csv_loader` $\leftarrow$ `store`.
- `tradingbot.data` may import `tradingbot.domain` and `tradingbot.logging` (plus `pydantic`, `PyYAML`, stdlib). It must **not** import `tradingbot.config`, network, database, or subprocess modules.
- `tradingbot.domain`, `tradingbot.config`, and `tradingbot.logging` never import `tradingbot.data`. Both directions are AST-enforced in `tests/unit/test_bootstrap_smoke.py`.

### 8.2 CSV Format

Header row required (line 1). Canonical columns:

| Column | Required | Meaning |
| :--- | :--- | :--- |
| `symbol` | optional | Must match the dataset config (case-insensitive) if present. |
| `timeframe` | optional | Must match the dataset config (for example `5m`) if present. |
| `open_time` | yes | Bar open, ISO-8601 **with explicit offset** (`Z` or `+HH:MM`). |
| `close_time` | yes | Bar end; see close-time semantics below. |
| `open`, `high`, `low`, `close` | yes | Positive plain decimals. |
| `volume` | yes | Non-negative plain decimal. |
| `is_closed` | yes | Exactly `true`, `false`, `1` or `0` (case-insensitive). |

```csv
symbol,timeframe,open_time,close_time,open,high,low,close,volume,is_closed
BTC/USDT,5m,2026-01-15T12:00:00.000Z,2026-01-15T12:05:00.000Z,100.10,100.90,100.05,100.50,12.500,true
BTC/USDT,5m,2026-01-15T12:05:00.000Z,2026-01-15T12:10:00.000Z,101.10,101.90,101.05,101.50,9.250,true
```

Column names can be remapped through `csv_schema`; `symbol`/`timeframe` columns can be disabled by setting them to `null`. Files are UTF-8 (a BOM is tolerated). Blank lines are warned about and never counted as rows. Unknown extra columns are ignored with a warning.

### 8.3 Timestamp Conventions

- All timestamps are normalized to UTC. **Naive timestamps, date-only values, epoch integers, and free-form text are rejected.**
- Candles use the domain's half-open `[open_time, close_time)` interval, with `close_time == open_time + timeframe.duration`.
- `close_time_semantics` (default `EXCLUSIVE`) can be set to `INCLUSIVE_LAST_MILLISECOND` for vendor files that store the bar's last instant (for example `12:04:59.999`). Exactly 1 ms is added, and the result must still equal the exact bar boundary; no other adjustment is ever applied.
- Decimals are parsed from text only (a strict ASCII plain-decimal grammar, scientific notation allowed) so `NaN`, `Infinity`, `1_000`, `1,5`, and non-ASCII digits are rejected and no float is involved.
- After the grammar check, prices (`open`/`high`/`low`/`close`) are bounded by `price_limits` and `volume` by `volume_limits` (default: the domain ceiling `DECIMAL(36, 18)`; see Section 4). Violations (for example `1e999999`, `1e-999999`, too many decimal places or integer digits, over-long text) are fatal `DECIMAL_OUT_OF_BOUNDS` row errors with a sanitized message and a truncated `raw_value`. Example narrower limits: `price_limits: {max_precision: 12, max_scale: 4}`.

### 8.4 Validation (never silently repairs, sorts, merges or discards)

| Check | Result |
| :--- | :--- |
| Missing/duplicate required header column | Fatal; loading stops, nothing is read. |
| Wrong field count, bad timestamp/decimal/boolean, OHLC or price/volume violation, bad close_time | Fatal row error (`CORRUPT_ROW`, `INVALID_*`); the row is rejected. |
| Symbol/timeframe label mismatch | Fatal row error. |
| Duplicate `open_time` | Fatal; **every** occurrence is rejected (no arbitrary winner). |
| Out-of-order row | Fatal; rejected, never reordered. |
| Step not a whole multiple of the timeframe | Fatal (`MISALIGNED_INTERVAL`). |
| Missing intervals | Warning by default; fatal with `gaps_are_fatal: true`. Nothing is ever synthesized, interpolated, or forward-filled. |
| Empty file / header-only file | Fatal (`EMPTY_FILE` / `EMPTY_DATASET`). |
| Unreadable file or invalid UTF-8 | `DatasetFileError` (no report possible). |

Every issue carries `source_file`, `row_number` (physical line, header is line 1), `column`, and a truncated `raw_value`.

### 8.5 Quality Reporting

`DataQualityReport` (frozen, JSON round-trippable) contains: source file name and SHA-256, symbol, timeframe, `rows_read`, `valid_rows`, `invalid_rows`, `excluded_rows`, `duplicate_count`, `gap_count`, `missing_interval_count`, `first_candle_time` / `last_candle_time` (candle `open_time`), `closed_candle_count`, `incomplete_candle_count`, `errors`, `warnings`, exact `error_count` / `warning_count`, `issues_truncated`, `gaps`, and a dataset `status` (`DataQualityStatus`).

- Accounting invariant: `rows_read == valid_rows + invalid_rows + excluded_rows`; the model validator also enforces status/error consistency.
- Status precedence: `INVALID` (any error) > `INCOMPLETE` (incomplete tail kept) > `GAP_DETECTED` > `DEGRADED` (non-cosmetic warnings such as excluded candles) > `OK`.
- Listed issues are capped by `max_reported_issues`; counts stay exact and `issues_truncated` is set.
- `strict: true` (default) raises `DatasetValidationError` (with `.report`) on any fatal error. `strict: false` is a diagnostic mode returning valid rows plus an `INVALID` report; the store never lets such a series produce an `OK` snapshot.

### 8.6 Incomplete-Candle Behavior (`incomplete_candle_policy`)

- `REJECT` (default): any `is_closed=false` row is a fatal error.
- `KEEP_AS_TAIL`: only the final row may be incomplete; it is kept, reported, and the dataset becomes `INCOMPLETE`. Any other incomplete row is fatal.
- `EXCLUDE`: incomplete rows are excluded, counted in `excluded_rows`, and reported (dataset `DEGRADED`).

### 8.7 Access Interfaces (`HistoricalCandleStore`)

- Implements both `MarketDataProvider` and `CandleRepository` (runtime-checkable Protocols from Stage 1).
- `fetch_candles` / `get_candles(symbol, timeframe, start, end)`: returns an immutable, ascending tuple of candles **fully contained** in `[start, end)` (`start <= open_time` and `close_time <= end`); a bar still forming at `end` is never returned. Naive times or `end <= start` raise `ValueError`.
- `save_candles`: in-memory, idempotent, atomic. Conflicting or grid-misaligned candles raise `CandleConflictError`; series that came from a loaded dataset are read-only (`ReadOnlySeriesError`).
- `create_snapshot(symbol, timeframe, as_of, lookback, ...)` builds a `MarketSnapshot` using only closed candles with `close_time <= as_of` (no look-ahead). `latest_bar_time` is the `close_time` of the latest closed candle; default allowed staleness is one timeframe duration. Quality precedence: `INVALID` > `INCOMPLETE` > `GAP_DETECTED` (gap inside the window) > `STALE` > `DEGRADED` (fewer than `lookback` candles) > `OK`. Regime is `UNKNOWN` and features are empty. Callers must still call `MarketSnapshot.require_decision_ready()`.

### 8.8 Dataset Configuration

`HistoricalDatasetConfig` (frozen, `extra="forbid"`, so credential-style keys are rejected) is loaded from YAML by `load_dataset_configs` (see `config/datasets.example.yaml`). `symbol`, `timeframe`, and `source_type` are required; `source_type` may be `HISTORICAL_FILE` or `SYNTHETIC` but never `EXCHANGE`. Relative paths resolve against the YAML file's directory.

```yaml
datasets:
  - path: ../data/raw/btcusdt_5m.csv
    symbol: BTC/USDT
    timeframe: 5m
    source_type: HISTORICAL_FILE
    incomplete_candle_policy: REJECT
    strict: true
```

### 8.9 Known Limitations

- The whole file is read into memory (no streaming or chunking); suited to research-scale CSVs.
- Interval alignment is relative to consecutive accepted candles, not an absolute exchange grid or trading calendar, so the loader cannot tell a legitimate market closure from a missing bar (both are reported as gaps).
- Duplicates are rejected wholesale rather than resolved by a configurable rule.
- One dataset per `(symbol, timeframe)`; no multi-file merging or resampling.
- The store is in-memory and not thread-safe; there is no persistent database or Parquet support.
- Decimal bounds are digit-based (default 18 integer digits and 18 decimal places); instruments needing more must be handled by an explicit, reviewed change to the domain ceiling. Bounds do not encode per-instrument tick or lot sizes.
- Stage 2 does not assess price outliers or volume anomalies; only structural integrity is validated.

---

## 9. Indicator Engine (Stage 3)

Standalone, deterministic, exchange-independent calculation of SMA, EMA, RSI, ATR, ADX and Bollinger Bands from validated closed candles. It produces **values only**: no signals, regimes, scores, entries, exits, risk, portfolio, execution or exchange access. All formulas, periods and thresholds below are conventions and **unvalidated hypotheses**, not proven profitable settings. Donchian channels and volume features (listed in the master spec Stage 3 deliverables) are intentionally deferred.

### 9.1 Layering and Dependency Graph

```text
indicators ---> domain          (Candle, MarketSnapshot, Decimal primitives)
indicators ---> pydantic + stdlib
```

- `indicators` imports only `tradingbot.domain`, `pydantic` and stdlib (no `data`, `config`, `logging`, network/process/DB modules, `math` or `random`). `domain`, `config`, `logging` and `data` never import `indicators`. Both are AST-enforced in `tests/unit/test_bootstrap_smoke.py`, along with a ban on `float` names and literals inside `indicators`.
- `Candle` and `MarketSnapshot` are reused, never duplicated. Strategies (Stage 5+) will consume `IndicatorSeries`; indicators never know about strategies.
- Modules: `models.py` (specs, `IndicatorPoint`, `IndicatorSeries`), `validation.py` (input gate), `calculations.py` (pure math), `engine.py` (public API), `exceptions.py`.

### 9.2 Public API

```python
from tradingbot.indicators import (
    AdxSpec, AtrSpec, BollingerSpec, EmaSpec, RsiSpec, SmaSpec,
    calculate_indicator, calculate_indicators, calculate_indicators_for_snapshot,
)

series = calculate_indicators_for_snapshot(
    snapshot,  # MarketSnapshot.require_decision_ready() is enforced first
    [EmaSpec(period=20), RsiSpec(period=14), BollingerSpec(period=20, multiplier=Decimal(2))],
)
latest = series[1].require_latest_ready()      # raises IndicatorNotReadyError during warm-up
rsi = latest.values["value"]
```

- `calculate_indicators(candles, specs, *, as_of=None)` and `calculate_indicator(...)` validate the candles once, then compute each spec independently. `calculate_indicators_for_snapshot(snapshot, specs)` calls `snapshot.require_decision_ready()` first (incomplete tail -> `IncompleteCandleError`; stale/gapped/degraded/invalid -> `StaleMarketDataError`) and uses `snapshot.timestamp` as `as_of`.
- Specs are frozen, strict Pydantic models in a discriminated union (`indicator` field), so they serialize and round-trip through JSON.
- Results are frozen: `IndicatorSeries(symbol, timeframe, spec, points)` with one `IndicatorPoint(open_time, status, values)` per input candle. `values` is a read-only `Decimal` map serialized as exact strings. `latest_as_of` is the close time of the latest candle (when the value became knowable).

### 9.3 Input Validation (rejected, never repaired)

`validate_candle_sequence` raises `InvalidIndicatorInputError` (a `ValueError`) and **no values are produced** for: empty input, mixed symbols or timeframes, any incomplete candle (`is_closed=False`, anywhere in the series), a candle closing after `as_of` (look-ahead), a naive `as_of`, duplicate timestamps, out-of-order candles, misaligned or overlapping candles, and missing intervals (gaps; the count is reported). Nothing is sorted, filled, interpolated, dropped or de-duplicated. Insufficient history is **not** an error: it yields `WARMUP` points only.

### 9.4 Formulas and Conventions

All indicators use **closes** (and highs/lows where noted) of closed candles; value at candle `t` uses only candles `<= t`. A truncated series reproduces the prefix of the full series exactly (tested).

| Indicator | Definition | First value at index | Candles needed |
| :--- | :--- | :--- | :--- |
| SMA(n) | mean of last `n` closes | `n-1` | `n` |
| EMA(n) | `alpha = 2/(n+1)`; seed = SMA of first `n` closes; `EMA_t = EMA_{t-1} + alpha (P_t - EMA_{t-1})` | `n-1` | `n` |
| RSI(n), `n>=2` | Wilder: seed `AG`,`AL` = mean gains/losses of first `n` changes; then `AG_t = (AG_{t-1}(n-1) + gain_t)/n` (same for `AL`); `RSI = 100 AG/(AG+AL)` (equals `100 - 100/(1+AG/AL)`) | `n` | `n+1` |
| ATR(n) | `TR_t = max(H-L, abs(H-C_prev), abs(L-C_prev))` (gaps use the previous close); seed = mean of `TR_1..TR_n`; `ATR_t = (ATR_{t-1}(n-1) + TR_t)/n` | `n` | `n+1` |
| ADX(n), `n>=2` | `+DM = H_t-H_{t-1}` if larger than `L_{t-1}-L_t` and `>0`, else 0 (and symmetric `-DM`); TR, `+DM`, `-DM` smoothed Wilder-style (seed = sum of indices `1..n`; `S_t = S_{t-1} - S_{t-1}/n + x_t`); `DI = 100 S(DM)/S(TR)`; `DX = 100 abs(+DI - -DI)/(+DI + -DI)`; ADX seed = mean of the first `n` DX; then `ADX_t = (ADX_{t-1}(n-1) + DX_t)/n` | `2n-1` | `2n` |
| Bollinger(n, k), `n>=2` | middle = SMA(n); sigma = **population** standard deviation (divisor `n`); upper/lower = middle +/- `k` sigma (`0 < k <= 10`) | `n-1` | `n` |

Periods are strict integers (`1..10_000`; `n>=2` where noted). `MAX_PERIOD` and `MAX_BOLLINGER_MULTIPLIER` are engineering guards, not tuned values.

**Degenerate cases (documented neutral conventions, status stays `READY`)**: a window with no price movement gives RSI `50`; zero gains gives RSI `0`; zero losses gives RSI `100`; zero smoothed true range gives `+DI = -DI = 0`; `+DI + -DI = 0` gives `DX = 0`; constant prices give Bollinger bands equal to the mean; zero ranges give ATR `0`. A lower Bollinger band can be zero or negative on a very volatile window and is reported as calculated.

### 9.5 Warm-up Behavior

The first `spec.min_candles - 1` points are `WARMUP`. `WARMUP` points carry **no values** (an empty map): zero is never a placeholder, and `IndicatorPoint` / `IndicatorSeries` validators enforce that `WARMUP` has no values, `READY` has exactly the spec's value names, and warm-up status matches `min_candles`. `require_ready()` / `require_latest_ready()` raise `IndicatorNotReadyError`. Feeding fewer candles than `min_candles` returns an all-`WARMUP` series. Because warm-up length depends on the candles supplied, the engine does not produce values for candles before the first supplied one; callers must supply enough history. Wilder/EMA recursions depend on their seed, so values early in a series differ slightly from a longer history; real use should discard additional history for convergence (a documented hypothesis, not a validated number).

### 9.6 Precision Handling

- Arithmetic is `Decimal` only; no binary floats anywhere in the package (AST-enforced).
- Every calculation runs in a dedicated local `decimal` context (100 significant digits, round-half-even, `InvalidOperation`/`DivisionByZero`/`Overflow`/`Underflow` trapped), so results never depend on the caller's ambient context (tested with a 5-digit ambient context). With inputs bounded by the Stage 2.1 limits (18 integer + 18 decimal digits), sums, differences and products are exact; only division and square root round, at about `1e-100` relative error.
- Recursive state is carried at working precision. Each **output** value is quantized once to exactly 18 decimal places (round-half-even), so a value never accumulates output-rounding error.
- Output values pass through the domain `Decimal` bounds; an indicator value that exceeds them (for example an extreme Bollinger band) raises a Pydantic `ValidationError` instead of returning an out-of-bounds value (fail closed).
- Specs' `multiplier` uses the exact bounded `PositiveDecimal` type, so `1e999999`, `NaN` and infinities are rejected.

### 9.7 Verification Strategy

Expected values are independent of the implementation: hand-derived worked examples (SMA, EMA, RSI, ATR with a gap, ADX, Bollinger including `sqrt(2/3)`), plus exact-rational (`fractions.Fraction`) reference implementations in `tests/unit/indicator_reference.py` that use different algebraic forms (RSI via `100 - 100/(1+RS)`, ATR/ADX average-form smoothing, Bollinger via `E[x^2] - E[x]^2` with an integer square root) on a deterministic pseudo-random OHLC walk. Further tests cover warm-up boundaries, invalid periods, flat/constant series, zero gains/losses, ordering, duplicates, gaps, incomplete candles, `as_of` look-ahead, snapshot gating, determinism, ambient-context independence, no-look-ahead prefix stability, serialization and output bounds.

### 9.8 Known Limitations

- Calculations are full-series batch recomputations (no incremental/streaming update); historical and snapshot windows only.
- Warm-up equals the minimum candle count; Wilder smoothing keeps long-run memory of the seed, so very short histories are less converged than long ones.
- Closes-only SMA/EMA/RSI/Bollinger; no alternative price source selection, no alternative smoothing (for example Cutler RSI, simple-average ATR) and no sample-standard-deviation option.
- Neutral degenerate-case conventions (RSI 50, DI/DX 0) are documented choices, not market-validated.
- One `symbol` and `timeframe` per call; no multi-timeframe alignment; no volume-based indicators; no Donchian channels (deferred).
- Output values are limited by the domain Decimal bounds (see 9.6).

---

## 10. Market Regime Detector (Stage 4)

A deterministic, rule-based, explainable classifier that labels the market state at the latest closed candle of a decision-ready `MarketSnapshot`. It produces **descriptive context only**: no signals, entries, exits, scores, sizing, portfolio, risk-engine changes, execution or exchange access. Every rule, threshold and weight is an **unvalidated research hypothesis**. The classifier has not been shown to predict anything or to be profitable.

### 10.1 Layering and Dependency Graph

```text
regime ---> indicators ---> domain
regime ---> domain
regime ---> pydantic, PyYAML (config loader only), safe stdlib
```

- `regime` imports only `domain`, `indicators`, `pydantic`, `yaml` and stdlib (no `data`, `config`, `logging`, network/process/DB modules, `math` or `random`; no `float`). No other layer imports `regime`. All AST-enforced in `tests/unit/test_bootstrap_smoke.py`.
- The existing Stage 1 `Regime` enum is reused unchanged. Indicators are not recomputed: EMA, ADX and ATR come from the Stage 3 engine (`calculate_indicators_for_snapshot`). Classification logic lives only in `regime`.
- Modules: `config.py` (`RegimeConfig`, YAML loader, fingerprint), `models.py` (`RegimeClassification`, `RegimeReason`, evidence enums), `features.py` (derived features), `rules.py` (pure evidence and precedence functions), `detector.py` (`classify_regime`), `exceptions.py`.
- `MarketSnapshot.regime` is never mutated; consumers read `RegimeClassification.regime`.

### 10.2 Regime Definitions

| Regime | Meaning in this detector |
| :--- | :--- |
| `UPTREND` / `DOWNTREND` | Strong ADX **and** EMA order, slow-EMA slope, DI ordering and the close's side of the mid EMA all agree on one direction |
| `RANGE` | Positive evidence of directionless, quiet price action: weak ADX, flat slow EMA, narrow fast/slow EMA spread |
| `EXPANSION` | ATR as a fraction of price is at least `expansion_ratio` times its own recent baseline |
| `HIGH_VOLATILITY` | ATR as a fraction of price is at or above an absolute configured limit |
| `UNKNOWN` | Fail-safe: bad or insufficient data, conflicting evidence, indeterminate strength, or no rule matched |

### 10.3 Inputs and Features

All values are read at the latest closed candle `t` or from candles strictly before it. The Stage 3 outputs are already quantized to 18 decimal places; derived features are `Decimal`, computed in a local 100-digit context and quantized to 18 places (round-half-even).

| Feature | Definition |
| :--- | :--- |
| `close` | close of candle `t` |
| `ema_fast`, `ema_mid`, `ema_slow` | EMA(20), EMA(50), EMA(200) (periods configurable) |
| `adx`, `plus_di`, `minus_di` | Stage 3 ADX(14) with +DI/-DI |
| `atr` | Stage 3 ATR(14) |
| `atr_fraction` | `ATR_t / close_t` |
| `slow_slope` | `(EMA_slow[t] - EMA_slow[t-k]) / EMA_slow[t-k]`, `k = slope_lookback` |
| `atr_baseline` | arithmetic mean of `ATR_i / close_i` for the `B = baseline_lookback` candles `t-B .. t-1` (strictly prior; excludes `t`) |
| `atr_ratio` | `atr_fraction / atr_baseline`; **absent** only when the baseline is exactly `0` (undefined) |

A feature whose inputs are not all available is absent from the result (`unavailable_features` lists the required ones); nothing is replaced by zero or any default. Because ratios divide 18-place indicator outputs, they carry about `1e-18 / value` relative rounding error (a few units in the 16th significant digit), which is far below any threshold's meaning.

### 10.4 Classification Hierarchy

Evaluated in this order; the first stage that decides, decides.

1. **Gate 0, data quality.** `MarketSnapshot.require_decision_ready()` must pass (closed tail, fresh, quality `OK`) and the Stage 3 candle validator must accept the candles (closed, contiguous, ordered, no look-ahead past the snapshot timestamp). Otherwise: `UNKNOWN` + `DATA_QUALITY_REJECTED`. This is not configurable.
2. **Gate 1, history.** Fewer than `min_history_candles` candles: `UNKNOWN` + `INSUFFICIENT_HISTORY`.
3. **Gate 2, availability.** Any required feature absent: `UNKNOWN` + `INDICATOR_UNAVAILABLE`. (The config validator guarantees availability once Gate 1 passes, so this is a defensive fail-safe.)
4. **Rule groups, in `precedence` order** (default `HIGH_VOLATILITY`, `EXPANSION`, `TREND`, `RANGE`); the first that matches decides:
   - `HIGH_VOLATILITY`: `atr_fraction >= high_volatility_atr_fraction`.
   - `EXPANSION`: `atr_fraction > 0` and `atr_fraction >= expansion_ratio * atr_baseline` (no division, so a zero baseline is defined: positive volatility appearing from a flat baseline is an expansion; zero stays normal).
   - `TREND`: `adx >= trend_adx_threshold` and **all four** conditions agree. UP: `ema_fast > ema_mid > ema_slow`, `slow_slope >= +min_trend_slope`, `plus_di > minus_di`, `close > ema_mid`. DOWN: the mirror image. Strong ADX with any disagreement is `CONFLICTING` and does not match.
   - `RANGE`: `adx <= range_adx_max`, `abs(slow_slope) <= flat_slope_max` and `abs(ema_fast - ema_slow) <= max_ema_spread * close`.
5. **Fallback: UNKNOWN.** Reason is `CONFLICTING_EVIDENCE` (strong ADX, disagreement), `TREND_STRENGTH_INDETERMINATE` (ADX between the range and trend thresholds) or `TREND_STRENGTH_WEAK` + `NO_REGIME_RULE_MATCHED` (weak ADX but the range conditions fail). RANGE is never the fallback.

Boundary semantics: every threshold comparison is inclusive (`>=` for triggers, `<=` for range limits) and tested exactly at, just below and just above each boundary.

**Why this order.**
- Safety first: invalid, stale or thin data can never receive a normal regime, and the gates cannot be configured away.
- `HIGH_VOLATILITY` is first because EMA/ADX are lagging statistics: a trend or range label is least reliable exactly when risk is highest, and downstream consumers should treat this state as risk-off. `EXPANSION` follows because rapidly changing volatility likewise makes trend/range statistics unreliable, but it is a lesser condition.
- `TREND` precedes `RANGE`, and the two are mutually exclusive by construction (`range_adx_max < trend_adx_threshold`; config validation also requires `TREND` before `RANGE` in `precedence`).
- Every evidence dimension is evaluated independently of precedence and reported in the result (`trend_evidence`, `volatility_evidence`, `indicators`), so directional context survives when volatility wins.

### 10.5 Configuration (`RegimeConfig`)

Frozen, strict, `extra="forbid"`; all values are hypotheses with safe defaults. The data-quality gates have no configuration field. Loadable with `load_regime_config(path)` from `config/regime.example.yaml` (single top-level `regime:` mapping; quote decimals). It is deliberately not part of the Stage 0 `AppConfig`.

| Field | Default | Rule |
| :--- | :--- | :--- |
| `ema_fast_period` / `ema_mid_period` / `ema_slow_period` | 20 / 50 / 200 | strict int 2..1000, `fast < mid < slow` |
| `adx_period`, `atr_period` | 14, 14 | strict int (ADX 2..1000, ATR 1..1000) |
| `slope_lookback` (k) | 20 | strict int 1..1000 |
| `baseline_lookback` (B) | 50 | strict int 2..1000 |
| `min_history_candles` | 400 | `required_candles <= value <= 5000`, where `required_candles = max(slow + k, 2*adx_period, atr_period + 1 + B)` (220 by default); 400 roughly lets the SMA-seeded slow EMA converge |
| `trend_adx_threshold` | 25 | in (0, 100) |
| `range_adx_max` | 20 | in [0, 100) and strictly `< trend_adx_threshold` |
| `min_trend_slope` | 0.002 | in (0, 1] |
| `flat_slope_max` | 0.0005 | in [0, 1] and strictly `< min_trend_slope` |
| `max_ema_spread` | 0.01 | in (0, 1] |
| `expansion_ratio` | 1.5 | in (1, 10] |
| `high_volatility_atr_fraction` | 0.03 | in (0, 1]; **timeframe dependent**, use one config per timeframe |
| `precedence` | HIGH_VOLATILITY, EXPANSION, TREND, RANGE | each group exactly once, `TREND` before `RANGE` |

`RegimeConfig.fingerprint()` is a SHA-256 over canonical sorted JSON of every field plus `REGIME_MODEL_VERSION` (numerically equal decimals hash identically). The result carries the fingerprint, and a result validator rejects a fingerprint that does not match its embedded `thresholds`.

### 10.6 Output Model (`RegimeClassification`)

Frozen, strict, JSON-round-trippable. Fields: `symbol`, `timeframe`, `as_of` (snapshot timestamp), `regime`, `reasons` (ordered, primary first, unique), `trend_evidence` (`UP`/`DOWN`/`NONE`/`CONFLICTING`/`UNAVAILABLE`), `volatility_evidence` (`NORMAL`/`EXPANDING`/`HIGH`/`UNAVAILABLE`), `indicators` (read-only `Decimal` map, available features only), `unavailable_features`, `thresholds` (the full `RegimeConfig`), `config_fingerprint`, `model_version`, `data_quality` (`decision_ready`, snapshot status, staleness, age, latest bar time, candle count, failure detail), and the source timestamps `first_candle_open_time`, `latest_candle_open_time`, `latest_candle_close_time`.

Invariants enforced by validators: `UNKNOWN` requires a blocking reason; a classified regime carries no blocking reason and requires decision-ready data; evidence must be consistent with the regime (for example `UPTREND` requires `trend_evidence=UP`); data-unavailable results report `UNAVAILABLE` evidence; look-ahead timestamps are rejected (except in a rejected result describing the offending data).

**No confidence score.** The rules are binary threshold tests; a percentage would be arbitrary. Reason codes, indicator values and the embedded thresholds show how close a result was to a boundary.

### 10.7 Reason Codes

Each code has exactly one meaning (documented on `RegimeReason`).

| Code | Meaning |
| :--- | :--- |
| `DATA_QUALITY_REJECTED` | Snapshot not decision-ready, or candles failed indicator-input validation (gap, look-ahead, ordering, incomplete) |
| `INSUFFICIENT_HISTORY` | Fewer candles than `min_history_candles` |
| `INDICATOR_UNAVAILABLE` | A required feature is not available |
| `VOLATILITY_ABOVE_THRESHOLD` | `atr_fraction >= high_volatility_atr_fraction` |
| `VOLATILITY_EXPANDING` | `atr_fraction >= expansion_ratio * baseline` (and positive) |
| `VOLATILITY_WITHIN_LIMITS` | Neither volatility condition holds |
| `TREND_ALIGNMENT_CONFIRMED` | EMA order, slope, DI ordering and price side agree (direction in `trend_evidence`) |
| `TREND_STRENGTH_SUFFICIENT` | `adx >= trend_adx_threshold` |
| `TREND_STRENGTH_WEAK` | `adx <= range_adx_max` |
| `TREND_STRENGTH_INDETERMINATE` | `range_adx_max < adx < trend_adx_threshold` |
| `CONFLICTING_EVIDENCE` | Sufficient strength but the directional conditions disagree |
| `RANGE_CONDITIONS_MET` | Weak ADX, flat slow EMA and narrow EMA spread |
| `NO_REGIME_RULE_MATCHED` | Usable data but no regime rule matched (fail-safe UNKNOWN) |

Blocking codes (UNKNOWN only): `DATA_QUALITY_REJECTED`, `INSUFFICIENT_HISTORY`, `INDICATOR_UNAVAILABLE`, `TREND_STRENGTH_INDETERMINATE`, `CONFLICTING_EVIDENCE`, `NO_REGIME_RULE_MATCHED`. Volatility codes are also appended as context to trend, range and unknown results when they hold.

### 10.8 UNKNOWN and Data-Quality Behavior

`classify_regime(snapshot, config=None)` never raises for data problems. Anything that is not decision-ready yields `UNKNOWN` with the failure recorded in `data_quality` (`decision_ready=False`, snapshot status, staleness, and a bounded detail string naming the underlying error). Rejected: stale, `DEGRADED`/`STALE`/`GAP_DETECTED`/`INCOMPLETE`/`INVALID` quality, an incomplete candle anywhere (defense in depth beyond the domain model), hidden gaps (never filled), candles closing after the snapshot timestamp, and empty snapshots. Programming errors (invalid configuration objects) still raise. Downstream stages must treat `UNKNOWN` as no-trade.

### 10.9 Example Classifications

Synthetic fixtures (5m candles, default config); expected regimes follow from how each series was built:

| Series | Regime | Reasons (in order) |
| :--- | :--- | :--- |
| 500 candles compounding +0.3% each | `UPTREND` | `TREND_ALIGNMENT_CONFIRMED`, `TREND_STRENGTH_SUFFICIENT`, `VOLATILITY_WITHIN_LIMITS` |
| 500 candles compounding -0.3% each | `DOWNTREND` | same, with `trend_evidence=DOWN` |
| 500 candles of a period-8 triangle wave | `RANGE` | `RANGE_CONDITIONS_MET`, `TREND_STRENGTH_WEAK`, `VOLATILITY_WITHIN_LIMITS` |
| 450 calm, then 10 candles with ~1.2% ranges | `EXPANSION` | `VOLATILITY_EXPANDING` |
| 450 calm, then 50 candles with ~6% ranges | `HIGH_VOLATILITY` | `VOLATILITY_ABOVE_THRESHOLD` |
| 470 rising candles, then 30 falling | `UNKNOWN` | `CONFLICTING_EVIDENCE`, `TREND_STRENGTH_SUFFICIENT`, `VOLATILITY_WITHIN_LIMITS` |
| 10 candles | `UNKNOWN` | `INSUFFICIENT_HISTORY` |
| stale or degraded snapshot | `UNKNOWN` | `DATA_QUALITY_REJECTED` |

### 10.10 Limitations

- The master-spec expansion definition (compression, then a confirmed range break, then rising volatility) is only approximated by ATR-versus-baseline. Donchian/range-break evidence is not available (deferred in Stage 3) and is not used.
- Spread, liquidity, volume, realized-volatility percentile and multi-timeframe filters are not used (no such data exists yet); the master-spec "stale data" risk-off condition is handled by the data-quality gate.
- A perfectly flat, zero-range market is reported as `RANGE`; a first non-zero range after a zero baseline is reported as `EXPANSION`.
- One configuration applies to one timeframe; the absolute ATR-fraction limit must be set per timeframe. There are no per-symbol or per-timeframe overrides.
- The slow EMA is SMA-seeded and only approximately converged at the default 400 candles; `min_history_candles` is a hypothesis, not a validated number.
- The classifier is stateless: there is no hysteresis, minimum regime duration or transition smoothing, so labels can flip when features sit near a threshold.
- No confidence measure, no calibration, and no evidence of predictive value or profitability. Thresholds must be evaluated (Stages 8-9) before being relied upon.
- Zero-valued features can serialize in scientific notation (for example `0E-18`), a cosmetic artifact of the Stage 3 18-place quantization; the value round-trips exactly.
