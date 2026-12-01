# Trading Bot — Master Development Specification & Cursor Prompt Pack

**Version:** 1.0  
**Purpose:** Build a modular, systematic, risk-first trading bot with realistic research, backtesting, paper trading, and carefully controlled live deployment.

> This is an engineering and research specification. Trading rules and parameter values are hypotheses, not proven profitable settings. No stage should enable live trading by default.

## 1. Project mission and MVP scope

Build a system that:
- Ingests, validates, stores, and updates market data.
- Computes indicators without look-ahead bias.
- Classifies market regimes.
- Generates independently testable strategy signals.
- Scores signals, with hard risk vetoes.
- Sizes positions based on risk, stops, costs, and account constraints.
- Simulates and eventually executes orders.
- Manages positions and exits.
- Logs all decisions, orders, fills, errors, and risk events.
- Evaluates performance using realistic costs and robust validation.

**MVP boundaries:** one exchange, one asset class (chosen explicitly), a limited configurable universe, candle-based strategies, backtest and paper modes first. Avoid multi-exchange, machine-learning prediction, leverage-heavy features, arbitrage, and live execution until validated.

## 2. Suggested stack and engineering standards

- Python 3.12+
- FastAPI only for a later API/service layer; avoid adding a server if the MVP doesn't need it.
- NumPy and Pandas; indicators should be implemented or used through vetted libraries and tested against reference values.
- PostgreSQL for durable state; Alembic for migrations. SQLite may be used for early local tests if interfaces remain portable.
- CCXT only after exchange capabilities are verified for the chosen exchange and market.
- Pytest, type hints, Ruff (lint/format), structured JSON logs, Docker, YAML configuration, environment variables for secrets.
- Dependency pinning, reproducible builds, UTC timestamps, explicit decimal/precision handling for order values.
- Use a layered architecture; no strategy module may place orders or bypass risk controls.

## 3. Architecture and contracts

Suggested modules:
- `config/`: typed config, validation, safe defaults
- `domain/`: models, enums, contracts, domain exceptions
- `data/`: market data providers, normalization, validation, storage
- `indicators/`: pure indicator functions and caching
- `regime/`: regime classifier
- `strategies/`: strategy interfaces and individual strategies
- `signals/`: scoring, signal aggregation, conflict resolution
- `risk/`: risk checks, sizing, portfolio constraints, kill switch
- `backtest/`: simulation, portfolio, fill and cost models
- `execution/`: exchange adapter, order manager, reconciliation (later)
- `portfolio/`: positions, equity, realized/unrealized PnL
- `monitoring/`: metrics, alerting, dashboard (later)
- `storage/`: persistence and repositories
- `tests/`: unit, integration, property, regression tests
- `scripts/`: controlled utility scripts
- `docs/`: decisions, runbooks, specifications

Core contracts (use typed models):
- `Candle`: exchange, symbol, timeframe, open_time, open, high, low, close, volume, close_time, source; timestamps UTC; clearly mark whether candle is closed.
- `MarketSnapshot`: candles/features needed for a decision, timestamp, data quality status.
- `Regime`: `UPTREND`, `DOWNTREND`, `RANGE`, `EXPANSION`, `HIGH_VOLATILITY`, `UNKNOWN`.
- `Signal`: strategy_id, symbol, timestamp, side (`LONG`, `SHORT`, `FLAT`), entry_type, proposed_entry, proposed_stop, optional target, score, rationale/features, expiry, timeframe, regime.
- `OrderIntent`: desired action, symbol, side, quantity, order type, limit price if relevant, reduce-only if supported, signal id, idempotency key.
- `Position`: symbol, side, quantity, average entry, stop, optional target, unrealized PnL, timestamps, strategy attribution.
- `RiskDecision`: approved/rejected, approved quantity, reason codes, limits snapshot.
- `ExecutionReport`: order ids, statuses, fills, fees, slippage, timestamps.
- Every decision should be traceable to source data, config version, strategy version, and event log.

## 4. Trading research rules (initial hypotheses)

### 4.1 Market regime classifier
Use completed candles only. Initial regime features:
- EMA 20, EMA 50, EMA 200
- EMA 200 slope over a configurable lookback
- ADX 14
- ATR 14 and ATR as a fraction of price
- recent range / Donchian levels
- optionally volume and relative volume

Initial rule hypotheses (must be configurable and evaluated):
- Uptrend: EMA50 > EMA200, EMA200 slope positive, ADX >= configured trend threshold.
- Downtrend: EMA50 < EMA200, EMA200 slope negative, ADX >= configured trend threshold.
- Range: ADX below configured range threshold and EMA50 slope relatively flat, with no trend rule taking precedence.
- Expansion: compression detected in recent range/volatility followed by a confirmed range break and rising volatility.
- High-volatility / risk-off: ATR fraction or realized volatility exceeds configured percentile/limit, spread is abnormal, data is stale, or liquidity conditions fail.
- Unknown: conflicting or insufficient data. Default is no trade.

Thresholds are research parameters, not universal constants. Avoid arbitrary hard-coded thresholds.

### 4.2 Trend-following strategy
Long eligibility (initial hypothesis):
- regime is uptrend
- EMA20 > EMA50
- higher-timeframe filter agrees if enabled
- entry is either a confirmed breakout above a prior Donchian/range high, or a pullback followed by a confirmed resumption signal
- no hard risk veto

Short logic mirrors long conditions in a downtrend. Define entry methods separately; do not blend them without attribution. Signals occur on completed bars unless explicitly modeled otherwise.

### 4.3 Mean-reversion strategy
- Only eligible in a range regime; trend/risk-off regimes veto this strategy.
- Use Bollinger Bands (20, configurable standard deviation) and RSI (test RSI2 and RSI14 as separate variants).
- Candidate long: price closes beyond lower band and RSI is extreme, followed by a defined reversal confirmation.
- Candidate short mirrors long.
- Specify exit logic and stop before entry; no averaging down, martingale, or unbounded exposure.
- Treat thresholds as parameters and evaluate out-of-sample.

### 4.4 Momentum-breakout strategy
- Identify consolidation/compression using a defined range, ATR/volatility contraction, or Donchian width.
- Require confirmed breakout of a prior range boundary.
- Optional relative-volume confirmation where data quality is adequate.
- Reject breakout entries if spread, volatility, slippage estimate, or liquidity is unacceptable.
- Define initial stop and exit in advance.

### 4.5 Signal scoring
Create a transparent, configurable score for each strategy (initial illustrative weights only):
- long-term regime alignment: +2
- EMA alignment: +2
- trend-strength condition: +1
- confirmed breakout: +2
- volume confirmation: +1
- pullback/resumption confirmation: +1
- higher-timeframe agreement: +2
- unfavorable spread: -2 (also a hard veto if limit exceeded)
- extreme volatility: -3 (may be a hard veto)
- signal conflict: -2

Score must be strategy-specific; avoid double-counting correlated features. Score threshold is configurable and validated. A score can never override a risk veto. Persist score breakdown and rationale.

### 4.6 Exits
Support testable variants:
- hard stop: ATR- or structure-based, set at entry
- fixed R target
- partial exits
- trailing stop (ATR or structure)
- trend invalidation
- time-based exit
- strategy/regime exit

No stop widening to increase risk, no martingale, no loss-recovery risk escalation. Backtests must simulate stop gaps and slippage conservatively.

## 5. Risk specifications

Implement risk checks as a standalone engine, with deterministic tests and veto capability.

Initial hypotheses (configurable, not live defaults):
- risk budget per trade: 0.25%–0.50% equity in early simulations; evaluate before considering higher values
- maximum total open risk: configurable (initial research cap around 2%)
- daily loss limit: configurable (initial research limit around 1.5%)
- weekly loss limit: configurable (initial research limit around 4%)
- drawdown pause: configurable (research trigger around 10%, subject to review)
- limit concurrent positions and correlated exposures
- risk calculations account for fees, estimated slippage, stop distance, contract multipliers, and market precision

Position sizing baseline:
`risk_budget = equity * risk_fraction`
`unit_risk = abs(entry - stop) * contract_multiplier + estimated_cost_per_unit`
`qty = risk_budget / unit_risk`
Then round down to allowed lot precision and revalidate minimum order size, notional, margin, portfolio exposure, and total risk. Use correct contract specifications for spot, linear, inverse, and derivatives; do not assume formula above fits every instrument.

Risk vetoes include:
- stale, missing, malformed, or inconsistent data
- spread or slippage estimate above limit
- insufficient liquidity
- daily/weekly loss limit
- maximum exposure or correlated exposure breached
- drawdown state / risk-off state
- invalid stop or too-small stop distance
- quantity/notional/margin/precision constraints
- existing position/order conflicts
- trading disabled or kill switch engaged
- exchange/API state not reconciled

Risk controls:
- stop opening new trades after limit breach
- define whether reduce-only exits remain allowed (normally they must)
- cancellation/flattening behavior must be explicit and carefully tested
- manual reset or controlled recovery after shutdown; no automatic revenge trading

## 6. Data and execution requirements

### Data
- UTC throughout; preserve exchange timestamps and source.
- Handle missing, duplicate, out-of-order, delayed, partial, and malformed candles.
- Use closed-candle rules consistently; prevent look-ahead and future leakage.
- Store raw/normalized data and metadata where feasible.
- Track data quality and freshness.
- Respect exchange rate limits.
- Validate OHLC invariants and nonnegative volume where applicable.
- For historical simulation, avoid survivorship bias where applicable and document data limitations.

### Execution (later stages)
- exchange adapter with capability discovery and normalized errors
- order state machine; persist intent before submission
- idempotency keys; timeout-safe reconciliation rather than blind retries
- partial-fill handling, fee tracking, cancel/replace
- limit price, tick size, lot size, minimum notional and contract rules
- order and position reconciliation against exchange
- use reduce-only when supported and appropriate
- simulated slippage/latency and live execution cost tracking
- no withdrawals; keys must be restricted to necessary permissions, stored securely, never logged, and preferably IP-restricted
- live mode is disabled by default and requires explicit configuration, checks, and operator confirmation

## 7. Backtest standards

- Event-driven or carefully time-indexed simulation.
- Signals from closed bars; execution no earlier than the next realistic executable moment.
- Fees, spread, slippage, latency, funding/borrow costs if applicable.
- Conservative fill assumptions; model stop gaps.
- Partial fills or liquidity constraints where relevant.
- Equity, positions, orders and cash/margin tracked consistently.
- Avoid look-ahead bias, data leakage, and survivorship bias.
- Train/validation/test separation; walk-forward evaluation.
- Parameter stability analysis, not just best parameter selection.
- Stress tests: higher fees, slippage, missed fills, delayed data, volatile periods.
- Compare to appropriate benchmarks and simple baselines.
- Keep experiment metadata: data range, data source, code commit, config, parameter set, seed if relevant.

Metrics:
- net return and annualized return (where meaningful)
- max drawdown and recovery time
- Sharpe and Sortino (document annualization and assumptions)
- profit factor
- expectancy in currency and R
- win rate, average win, average loss
- turnover, exposure, trade count, average holding time
- fees, slippage and other costs as a proportion of gross/net PnL
- per-symbol, per-regime, per-strategy results
- robustness and out-of-sample metrics

Do not optimize solely for Sharpe, win rate, or total return. A backtest is not evidence of live profitability.

## 8. Development stages, deliverables, prompts, and acceptance criteria

### Stage 0 — Project bootstrap
**Deliverables:** repo structure, dependency management, lint/format, config, logging, README, CI basics, test scaffold.

**Acceptance:** fresh environment setup documented; tests pass; secrets excluded; no trading functionality.

### Stage 1 — Architecture and contracts
**Deliverables:** domain models, enums, interfaces, event contracts, ADRs, diagrams.

**Acceptance:** contracts validated; import boundaries sensible; tests cover invalid inputs; no exchange dependency in domain.

### Stage 2 — Market data engine
**Deliverables:** historical data loader, normalization, validation, storage interface, freshness checks.

**Acceptance:** bad data is rejected or flagged; timestamps standardized; fixtures reproducible; tests pass.

### Stage 3 — Indicator engine
**Deliverables:** EMA, SMA, RSI, ATR, ADX, Bollinger Bands, Donchian channels, volume features, tests.

**Acceptance:** reproducible outputs; warm-up rules documented; reference comparisons and leakage tests pass.

### Stage 4 — Regime detector
**Deliverables:** configurable regime classifier, feature summary, reason codes, tests.

**Acceptance:** deterministic classification; no tradeable classification from incomplete inputs; tests pass.

### Stage 5 — Strategy modules
**Deliverables:** strategy interface and three independent strategies, config, rationale, tests.

**Acceptance:** strategy logic pure or tightly isolated; signals explain why; no execution code.

### Stage 6 — Signal scoring and arbitration
**Deliverables:** score breakdown, strategy arbitration, conflict rules, tests.

**Acceptance:** score reproducible and auditable; conflicts produce deterministic outcomes.

### Stage 7 — Risk engine
**Deliverables:** risk budgets, position sizing, exposure limits, kill switch, veto reasons, tests.

**Acceptance:** every order intent requires risk approval; sizing never exceeds risk budget after rounding; vetoes cannot be bypassed; reduce-only exit policy documented.

### Stage 8 — Backtest engine
**Deliverables:** simulation engine, portfolio accounting, fill/cost model, metrics, experiment runner.

**Acceptance:** ledger reconciles; costs included; no signal fills on same candle unless a rigorously justified execution model permits it; tests pass.

### Stage 9 — Robustness and research validation
**Deliverables:** train/validation/test workflow, walk-forward tests, parameter sensitivity, stress tests, report.

**Acceptance:** out-of-sample metrics reported separately; sensitivity and cost stress included; no automatic strategy promotion.

### Stage 10 — Exchange adapter and order management (sandbox only)
**Deliverables:** adapter, capability checks, state machine, idempotency, reconciliation; sandbox/demo environment only.

**Acceptance:** no blind retries; order/position state reconciles; sandbox only; credentials never logged.

### Stage 11 — Paper trading
**Deliverables:** real-time data loop, simulated execution, paper ledger, monitoring, runbook.

**Acceptance:** paper-only enforcement verified; restart/recovery tested; paper trades auditable.

### Stage 12 — Monitoring and dashboard
**Deliverables:** operational dashboard, alerting, metrics, log/event viewer.

**Acceptance:** key events visible and alertable; secure access; no dashboard route bypasses safety.

### Stage 13 — Deployment and security hardening
**Deliverables:** deployment config, secrets management, backups, health checks, operational runbooks.

**Acceptance:** deployment reproducible; restore procedure tested; secrets redacted; safe defaults.

### Stage 14 — Controlled live readiness (not automatic)
**Deliverables:** readiness review, live-mode safeguards, operator checklist; only after prior gates.

**Acceptance:** signed off readiness evidence; explicit operator approval; live trading remains disabled until a separate deliberate action.
