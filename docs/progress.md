# Development Progress & Stage Gate Log

## Stage Summary

| Stage | Name | Status | Live Trading | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 0** | Project Bootstrap | **Complete** | Disabled (Fail-Closed) | Scaffold, typed config, UTC JSON logging, secret redaction, CI, 46 unit tests passing |
| **Stage 1** | Architecture & Contracts | **Complete** | Disabled (Fail-Closed) | Immutable domain models, enums, exceptions, events, protocols, `docs/architecture.md`, 110 unit tests passing (95.48% coverage) |
| **Stage 2** | Market Data Engine | **Complete** | Disabled (Fail-Closed) | Local-CSV loader, validation, `DataQualityReport`, in-memory `HistoricalCandleStore`, look-ahead-safe snapshots, dataset config, 269 unit tests passing (96.61% coverage) |
| **Stage 3** | Indicator Engine | **Complete** | Disabled (Fail-Closed) | Deterministic Decimal SMA, EMA, RSI, ATR, ADX, Bollinger Bands with explicit warm-up and strict input validation (Donchian and volume features deferred); 565 unit tests passing (96.98% coverage) |
| **Stage 4** | Regime Detector | **Complete** | Disabled (Fail-Closed) | Deterministic, explainable, configurable rule-based regime classification with stable reason codes and fail-safe UNKNOWN; 866 unit tests passing (97.27% coverage) |
| **Stage 5** | Strategy Modules | Not Started | Disabled | Trend, Mean-Reversion, Momentum-Breakout (isolated from execution) |
| **Stage 6** | Signal Scoring & Arbitration | Not Started | Disabled | Transparent scoring & conflict resolution |
| **Stage 7** | Risk Engine | Not Started | Disabled | Standalone position sizing, vetoes, drawdown & loss limits |
| **Stage 8** | Backtest Engine | Not Started | Disabled | Realistic next-bar execution, costs, ledger & metrics |
| **Stage 9** | Robustness & Validation | Not Started | Disabled | Train/val/test splits, walk-forward, sensitivity & stress tests |
| **Stage 10** | Exchange Adapter (Sandbox) | Not Started | Disabled | Sandbox-only order state machine, idempotency, reconciliation |
| **Stage 11** | Paper Trading | Not Started | Disabled | Live market data with simulated paper execution only |
| **Stage 12** | Monitoring & Dashboard | Not Started | Disabled | Metrics, alerts, operational visibility |
| **Stage 13** | Deployment & Hardening | Not Started | Disabled | Docker, backups, health checks, incident runbooks |
| **Stage 14** | Controlled Live Readiness | Not Started | Disabled | Separate operator audit & sign-off gate |

---

## Stage 0 — Acceptance Criteria & Verification Evidence

- **Fresh environment setup documented**: Documented in `README.md` with pinned `requirements.lock` and `requirements-dev.lock`.
- **Typed configuration & safe defaults**: `src/tradingbot/config/` enforces `mode: paper`, `live_trading_enabled: false`, `allow_withdrawals: false`, `sandbox: true`, `require_closed_candles: true`, exact `Decimal` conversion, and SHA-256 `config_hash` provenance.
- **Secrets excluded & redacted**: `.gitignore` blocks `.env*` and key files; YAML loader rejects credential keys; `src/tradingbot/logging/` scrubs literal secrets, sensitive keys, Bearer tokens, inline `key=value` pairs, and URL credentials across JSON logs and tracebacks.
- **No premature trading/execution logic**: Verified by `tests/unit/test_bootstrap_smoke.py`.

---

## Stage 1 — Acceptance Criteria & Verification Evidence

- **Contracts validated**: Implemented immutable (`frozen=True`, `extra="forbid"`) Pydantic v2 contracts for `Candle`, `DataFreshness`, `MarketSnapshot`, `Regime`, `Signal`, `OrderIntent`, `OrderFill`, `ExecutionReport`, `Position`, `RiskLimitsSnapshot`, `RiskDecision`, and discriminated-union `TradingDomainEvent`s.
- **Import boundaries sensible & enforced**: AST smoke test in `tests/unit/test_bootstrap_smoke.py` verifies `src/tradingbot/domain/` imports only Python stdlib and `pydantic` (zero dependencies on `config`, `logging`, or exchange/network libraries).
- **Incomplete-candle & look-ahead safeguards**: `Candle` enforces half-open `[open_time, close_time)` UTC boundaries (`close_time == open_time + timeframe.duration`) and explicit `is_closed`; `MarketSnapshot.require_decision_ready()` blocks incomplete, stale, or degraded bars.
- **Interfaces defined**: Minimal `Protocol` abstractions in `src/tradingbot/domain/interfaces.py` (`Clock`, `MarketDataProvider`, `Strategy`, `RiskEngine`, `ExecutionAdapter`, `CandleRepository`, `OrderRepository`, `AuditEventRepository`), with `ExecutionAdapter.submit_order` structurally requiring a `RiskDecision`.
- **Architecture documented**: Recorded in `docs/architecture.md` (layering, timestamp conventions, `Decimal` & deep-immutability conventions, `Signal` vs. `OrderIntent`, mandatory risk gate, domain events, and ADRs).
- **Verification checks executed**:
  - `.\.venv\Scripts\python.exe -m ruff check src tests` -> Passed (`All checks passed!`)
  - `.\.venv\Scripts\python.exe -m ruff format --check src tests` -> Passed (`27 files already formatted`)
  - `.\.venv\Scripts\python.exe -m mypy src tests` -> Passed (`Success: no issues found in 27 source files`)
  - `.\.venv\Scripts\python.exe -m pytest --cov=tradingbot --cov-report=term-missing` -> Passed (`110 passed in 0.85s`, `95.48%` total branch coverage)

---

## Stage 2 — Acceptance Criteria & Verification Evidence

- **Scope**: Historical, exchange-independent, local-CSV market data only. No exchange connectivity, streaming, strategies, indicators, regime detection, scoring, portfolio, risk, backtest, or database code. Stage 3 (Indicator Engine) has **not** been started.
- **CSV loader** (`src/tradingbot/data/csv_loader.py`): documented schema, exact `Decimal` parsing, UTC-normalized timestamps (naive/epoch rejected), configurable header mapping, optional symbol/timeframe columns, UTF-8 (BOM tolerated).
- **Validation** (`validation.py`, `csv_loader.py`): required columns, types, positive prices, non-negative volume, OHLC integrity, interval consistency, symbol/timeframe consistency, closed vs. incomplete semantics, duplicates, ordering, alignment, missing intervals, empty datasets. Nothing is silently repaired, sorted, merged, or discarded; every issue carries file and row number.
- **Quality reporting** (`quality.py`): frozen, JSON-round-trippable `DataQualityReport` with enforced accounting and status invariants; fatal errors are separated from warnings.
- **Missing data**: gaps are reported (warning, or fatal via `gaps_are_fatal`) and never synthesized, interpolated, or forward-filled.
- **Access layer** (`store.py`): `HistoricalCandleStore` implements `MarketDataProvider` and `CandleRepository`; deterministic ordering, non-mutating reads, symbol/timeframe/time-range filtering, and `MarketSnapshot` creation using only candles known at `as_of`.
- **Integrity**: no future leakage, window-level gap/stale/degraded/incomplete detection, INVALID diagnostic series never yield `OK` snapshots, and `MarketSnapshot.require_decision_ready()` is respected (tested).
- **Dataset config** (`config.py`, `config/datasets.example.yaml`): frozen Pydantic models, safe defaults (`strict`, `REJECT` incomplete policy, `EXCLUSIVE` close time), `EXCHANGE` source type rejected, unknown/credential keys rejected.
- **Architecture**: domain remains free of data infrastructure; `data` depends only on `domain`, `logging`, `pydantic`, `PyYAML`, and safe stdlib modules; inner layers never import `data`. All AST-enforced. Documented in `docs/architecture.md` Section 8.
- **Verification checks executed**:
  - `.\.venv\Scripts\python.exe -m ruff check src tests` -> Passed (`All checks passed!`)
  - `.\.venv\Scripts\python.exe -m ruff format --check src tests` -> Passed (`39 files already formatted`)
  - `.\.venv\Scripts\python.exe -m mypy src tests` -> Passed (`Success: no issues found in 39 source files`)
  - `.\.venv\Scripts\python.exe -m pytest --cov=tradingbot --cov-report=term-missing` -> Passed (`269 passed`, `96.61%` total branch coverage; the 90% threshold is unchanged)
- **Known limitations**: whole-file in-memory loading; alignment relative to consecutive candles (market closures are indistinguishable from gaps); duplicates rejected wholesale; one dataset per `(symbol, timeframe)`; in-memory, non-thread-safe store; no Parquet/database; no price-outlier detection. See `docs/architecture.md` Section 8.9.

---

## Stage 2.1 — Decimal Input Hardening (Complete)

- **Problem**: `parse_exact_decimal` (and the duplicate Stage 0 config parser) accepted pathological values such as `1e999999` / `1e-999999`; default-context `Decimal` arithmetic could round silently.
- **Fix (narrow)**: `DecimalLimits` / `DEFAULT_DECIMAL_LIMITS` (`DECIMAL(36, 18)` digit semantics, 128-char input cap), `validate_decimal_bounds`, `DecimalBoundsError`, and exact-arithmetic helpers `exact_add` / `exact_sum` (inexact, overflow, underflow, or out-of-bounds results raise). Applied in `parse_exact_decimal`, every domain decimal type, the Stage 0 config decimals, `ExecutionReport` quantity reconciliation, and the CSV loader (per-dataset `price_limits` / `volume_limits`, narrower-only, new `DECIMAL_OUT_OF_BOUNDS` issue code). CSV decimal grammar is now ASCII-only.
- **Unchanged**: exact `Decimal` representation (no float conversion, no normalization), existing domain/data/snapshot/risk gates, dependencies, and quality-gate configuration. No Stage 3 work was started.
- **Verification checks executed**:
  - `.\.venv\Scripts\python.exe -m ruff check src tests` -> Passed (`All checks passed!`)
  - `.\.venv\Scripts\python.exe -m ruff format --check src tests` -> Passed (`40 files already formatted`)
  - `.\.venv\Scripts\python.exe -m mypy src tests` -> Passed (`Success: no issues found in 40 source files`)
  - `.\.venv\Scripts\python.exe -m pytest --cov=tradingbot --cov-report=term-missing` -> Passed (`366 passed`, `96.75%` total branch coverage)

---

## Stage 3 — Indicator Engine (Complete)

- **Scope**: `src/tradingbot/indicators/` only: SMA, EMA, RSI, ATR, ADX and Bollinger Bands. No strategies, regime detection (Stage 4 is **not** started), scoring, entry/exit logic, risk, portfolio, execution, exchange connectivity, streaming, backtesting, optimization, ML or database code. Donchian channels and volume features from the master spec Stage 3 list are deferred. No new dependencies.
- **Design**: frozen, strict Pydantic specs in a discriminated union; immutable, JSON-serializable `IndicatorSeries` / `IndicatorPoint`; `WARMUP` points carry no values (never zero); `READY` points carry exactly the spec's value names.
- **Input safety**: `validate_candle_sequence` rejects (never repairs) empty input, mixed symbol/timeframe, incomplete candles, look-ahead beyond `as_of`, naive `as_of`, duplicates, out-of-order, misaligned/overlapping candles and gaps. `calculate_indicators_for_snapshot` enforces `MarketSnapshot.require_decision_ready()` first.
- **Conventions (approved)**: Wilder smoothing for RSI/ATR/ADX; EMA seeded with the SMA of the first `n` closes; Bollinger uses population standard deviation; degenerate windows use documented neutral values (RSI 50, DI = DX = 0) and stay `READY`.
- **Precision**: `Decimal` only (AST-enforced no floats); isolated 100-digit working context independent of the ambient context; outputs quantized once to 18 decimal places (round-half-even); out-of-bounds outputs fail closed.
- **Architecture**: `indicators` imports only `domain`, `pydantic` and stdlib; no other layer imports `indicators` (AST-enforced). Documented in `docs/architecture.md` Section 9.
- **Verification checks executed**:
  - `.\.venv\Scripts\python.exe -m ruff check src tests` -> Passed (`All checks passed!`)
  - `.\.venv\Scripts\python.exe -m ruff format --check src tests` -> Passed (`50 files already formatted`)
  - `.\.venv\Scripts\python.exe -m mypy src tests` -> Passed (`Success: no issues found in 50 source files`)
  - `.\.venv\Scripts\python.exe -m pytest --cov=tradingbot --cov-report=term-missing` -> Passed (`565 passed`, `96.98%` total branch coverage; the 90% threshold is unchanged)
- **Known limitations**: batch (non-incremental) recomputation; Wilder/EMA values depend on the seed so short histories are less converged; closes-only SMA/EMA/RSI/Bollinger; no alternative smoothing or sample-standard-deviation option; neutral degenerate conventions are unvalidated; no Donchian/volume indicators. See `docs/architecture.md` Section 9.8.

---

## Stage 4 — Market Regime Detector (Complete)

- **Scope**: `src/tradingbot/regime/` only. Descriptive classification into the existing Stage 1 `Regime` enum (`UPTREND`, `DOWNTREND`, `RANGE`, `EXPANSION`, `HIGH_VOLATILITY`, `UNKNOWN`). No strategies, signals, scoring, sizing, portfolio, risk-engine changes, execution, exchange connectivity, streaming, backtesting, optimization, ML or database code. Stage 5 (Strategy Modules) is **not** started. No new dependencies; the stage does not modify Stage 0-3 source code.
- **Classification**: decision-ready snapshot gate, history gate and availability gate come first (all produce `UNKNOWN`, none are configurable); then rule groups in a configurable, validated precedence (default `HIGH_VOLATILITY` > `EXPANSION` > `TREND` > `RANGE`); `UNKNOWN` is the fail-safe. RANGE requires positive evidence and is never a fallback. Details and rationale are in `docs/architecture.md` Section 10.
- **Indicators**: Stage 3 EMA(20/50/200), ADX(14) with +DI/-DI and ATR(14); derived `atr_fraction`, `slow_slope`, strictly-prior `atr_baseline` and `atr_ratio`. Nothing is recomputed in the regime layer and no missing value is defaulted.
- **Output**: frozen, serializable `RegimeClassification` with reason codes (`RegimeReason`), trend and volatility evidence, available indicator values, the thresholds used, a config SHA-256 fingerprint, a model version, data-quality context and source timestamps. No confidence score is provided (it could not be defined transparently).
- **Configuration**: `RegimeConfig` (strict, bounded, cross-validated) loadable from `config/regime.example.yaml` via `load_regime_config`; every value is an unvalidated hypothesis.
- **Architecture**: `regime` imports only `domain`, `indicators`, `pydantic`, `yaml` and stdlib; no other layer imports `regime`; no floats (AST-enforced).
- **Verification checks executed**:
  - `.\.venv\Scripts\python.exe -m ruff check src tests` -> Passed (`All checks passed!`)
  - `.\.venv\Scripts\python.exe -m ruff format --check src tests` -> Passed (`63 files already formatted`)
  - `.\.venv\Scripts\python.exe -m mypy src tests` -> Passed (`Success: no issues found in 63 source files`)
  - `.\.venv\Scripts\python.exe -m pytest --cov=tradingbot --cov-report=term-missing` -> Passed (`866 passed`, `97.27%` total branch coverage; the 90% threshold is unchanged)
- **Known limitations**: expansion is only an ATR-versus-baseline approximation (no compression or range-break evidence); no spread, liquidity, volume or multi-timeframe inputs; one config per timeframe; stateless (no hysteresis); `min_history_candles` is a hypothesis; flat zero-range markets classify as RANGE; no predictive or profitability claim. See `docs/architecture.md` Section 10.10.
