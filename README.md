# Trading Bot (`tradingbot`)

Modular, systematic, risk-first quantitative trading research and paper-trading platform built in Python 3.12+.

> **Safety Notice**: This repository is currently at **Stage 4 (Market Regime Detector) - complete**.
> - Default runtime mode is **`paper`**.
> - **Live trading (`mode: live` or `risk.live_trading_enabled: true`) is disabled and rejected at validation time.**
> - **Withdrawal permissions (`allow_withdrawals`) are unconditionally prohibited.**
> - No trading strategies, signals, exchange connectivity, or execution adapters exist yet. Stage 2 only reads local historical CSV files; Stage 3 only computes indicator values; Stage 4 only labels market conditions (descriptive context, not a signal or a validated predictor).

---

## Core Design Principles

1. **Risk-First & Fail-Closed**: Invalid configuration, unclosed-candle settings, non-sandbox flags, or attempts to enable live trading fail immediately at startup.
2. **Paper-First Progression**: Research $\rightarrow$ Backtest $\rightarrow$ Walk-Forward Validation $\rightarrow$ Sandbox Adapter $\rightarrow$ Paper Trading. Live readiness is gated behind Stage 14.
3. **Strict Layering**: Strategy modules (future Stage 5) will never place orders, access exchange endpoints, or bypass the standalone risk engine (Stage 7).
4. **Precision & Time Discipline**: Risk and monetary ratios use exact `Decimal` conversion (preventing IEEE-754 float drift). All timestamps are timezone-aware UTC (`Z`), statically enforced via Ruff `DTZ` rules.
5. **Defense-in-Depth Secret Hygiene**: Credentials can only be supplied via environment variables (`TRADINGBOT_API_KEY`, `TRADINGBOT_API_SECRET`, `TRADINGBOT_API_PASSPHRASE`), are rejected if placed in YAML files, are excluded from serialized config outputs, and are recursively redacted from structured logs and tracebacks.

---

## Repository Structure (Stages 0-4)

```text
t-bot/
├── .cursor/rules/trading-safety.mdc   # Workspace safety & stage-gate rules
├── .github/workflows/ci.yml           # Automated lint, format, mypy, pytest checks
├── config/
│   ├── default.yaml                   # Safe paper-only baseline defaults
│   ├── research.yaml                  # Research hypothesis overlay (Spec Section 11)
│   ├── datasets.example.yaml          # Example historical CSV dataset configuration (Stage 2)
│   └── regime.example.yaml            # Example regime detector thresholds (Stage 4, hypotheses)
├── docs/
│   ├── architecture.md                # Layering, domain contracts, Stage 2 data engine, Stage 3 indicators
│   ├── master_spec.md                 # Master Development Specification v1.0
│   └── progress.md                    # Stage tracking & verification evidence
├── src/tradingbot/
│   ├── config/                        # Immutable Pydantic v2 models, YAML+env loader, SHA-256 hash
│   ├── data/                          # Stage 2: CSV loader, validation, quality reports, candle store
│   ├── domain/                        # Stage 1: immutable domain models, enums, events, protocols
│   ├── indicators/                    # Stage 3: SMA, EMA, RSI, ATR, ADX, Bollinger (Decimal, warm-up aware)
│   ├── logging/                       # UTC JSON structured logging & recursive secret redaction
│   └── regime/                        # Stage 4: rule-based regime classifier with reason codes
├── tests/
│   ├── conftest.py                    # Isolated environment & logger fixtures
│   └── unit/                          # Unit tests (config, logging, domain, data, import boundaries)
├── .env.example                       # Safe environment variable template
├── .gitignore                         # Secret, virtualenv, cache & artifact exclusions
├── pyproject.toml                     # Package metadata, Ruff, Mypy, Pytest & Coverage config
├── requirements.lock                  # Pinned runtime dependencies
└── requirements-dev.lock              # Pinned development & test dependencies
```

---

## Environment Setup

### Prerequisites
- Python **3.12+**

### 1. Create and activate an isolated virtual environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
```

### 2. Install reproducible dependencies

For local development (editable install with pinned lockfile):
```powershell
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .
```

Or directly from `pyproject.toml`:
```powershell
python -m pip install -e ".[dev]"
```

### 3. Optional local `.env` overrides
Copy `.env.example` to `.env` if testing environment overrides locally:
```powershell
Copy-Item .env.example .env
```
Never place real live exchange keys or keys with withdrawal permissions in `.env`.

---

## Configuration & Logging Usage

```python
from tradingbot.config import load_config
from tradingbot.logging import configure_logging, get_logger

config = load_config("config/research.yaml")
configure_logging(config)

logger = get_logger("bootstrap")
logger.info("Stage 0 initialized", extra={"exchange": config.market.exchange})
```

### Configuration Precedence (Lowest $\rightarrow$ Highest)
1. Built-in `AppConfig` safe defaults (`mode="paper"`, `live_trading_enabled=False`, `sandbox=True`)
2. `config/default.yaml`
3. Explicit overlay YAML file (e.g., `config/research.yaml`)
4. Nested `TRADINGBOT__<SECTION>__<KEY>` environment variables (e.g., `TRADINGBOT__MODE=backtest`)

---

## Historical Market Data (Stage 2)

Stage 2 loads and validates **local historical OHLCV CSV files** (no exchange or network access). Full details are in `docs/architecture.md` Section 8.

**Expected CSV format** (UTC timestamps with explicit offset; `symbol`/`timeframe` columns optional):

```csv
symbol,timeframe,open_time,close_time,open,high,low,close,volume,is_closed
BTC/USDT,5m,2026-01-15T12:00:00.000Z,2026-01-15T12:05:00.000Z,100.10,100.90,100.05,100.50,12.500,true
```

**Usage:**

```python
from datetime import UTC, datetime
from pathlib import Path

from tradingbot.data import HistoricalCandleStore, load_dataset_configs, load_historical_csv
from tradingbot.domain import Timeframe

store = HistoricalCandleStore()
for dataset in load_dataset_configs(Path("config/datasets.example.yaml")):
    result = load_historical_csv(dataset)          # raises DatasetValidationError on fatal errors
    print(result.report.status, result.report.gap_count)
    store.add_dataset(result)

snapshot = store.create_snapshot(
    "BTC/USDT", Timeframe.M5, as_of=datetime(2026, 1, 15, 18, 0, tzinfo=UTC), lookback=200
)
snapshot.require_decision_ready()  # blocks stale, gapped, incomplete, or degraded data
```

Behavior highlights: naive timestamps are rejected; duplicates, out-of-order, and misaligned rows are rejected (never reordered or merged); missing intervals are reported and never filled; incomplete candles are rejected by default (`incomplete_candle_policy`); every issue is traceable to a file and row number. Decimal values are digit-bounded (default 18 integer digits and 18 decimal places, configurable narrower per dataset via `price_limits` / `volume_limits`), so pathological values such as `1e999999` are rejected as `DECIMAL_OUT_OF_BOUNDS`. Known limitations are listed in `docs/architecture.md` Section 8.9.

---

## Indicator Engine (Stage 3)

Stage 3 calculates SMA, EMA, RSI, ATR, ADX and Bollinger Bands from closed candles using exact `Decimal` arithmetic. It produces values only (no signals or decisions). Full details are in `docs/architecture.md` Section 9.

```python
from decimal import Decimal

from tradingbot.indicators import (
    AdxSpec, BollingerSpec, EmaSpec, RsiSpec, calculate_indicators_for_snapshot,
)

emas, rsis, adxs, bands = calculate_indicators_for_snapshot(
    snapshot,  # decision-readiness (closed, fresh, gap-free, OK quality) is enforced first
    [EmaSpec(period=20), RsiSpec(period=14), AdxSpec(period=14),
     BollingerSpec(period=20, multiplier=Decimal(2))],
)
rsi = rsis.require_latest_ready().values["value"]  # raises IndicatorNotReadyError during warm-up
```

Behavior highlights: warm-up points carry no values (never zero); duplicate, out-of-order, gapped, misaligned, mixed, incomplete, and look-ahead candles are rejected rather than repaired; outputs are quantized to 18 decimal places and are independent of the ambient `decimal` context; no floats are used. Indicator periods and multipliers are unvalidated hypotheses. Known limitations are in `docs/architecture.md` Section 9.8.

---

## Market Regime Detector (Stage 4)

Stage 4 labels the market at the latest closed candle as `UPTREND`, `DOWNTREND`, `RANGE`, `EXPANSION`, `HIGH_VOLATILITY` or `UNKNOWN` using deterministic, configurable rules over the Stage 3 indicators. The label is descriptive context only: it is not a trading signal, and the rules are unvalidated hypotheses with no demonstrated predictive value. Full details (hierarchy, thresholds, reason codes, limitations) are in `docs/architecture.md` Section 10.

```python
from pathlib import Path

from tradingbot.regime import classify_regime, load_regime_config

config = load_regime_config(Path("config/regime.example.yaml"))  # or RegimeConfig() defaults
result = classify_regime(snapshot, config)  # never raises for data problems
print(result.regime, [reason.value for reason in result.reasons])
print(result.indicators["adx"], result.config_fingerprint)
```

Behavior highlights: stale, degraded, gapped, incomplete or look-ahead data, too little history, or unavailable indicators always yield `UNKNOWN` with a stable reason code (`DATA_QUALITY_REJECTED`, `INSUFFICIENT_HISTORY`, `INDICATOR_UNAVAILABLE`); the data-quality gates cannot be configured away; `RANGE` needs positive evidence and is never a fallback; conflicting evidence yields `UNKNOWN`; the default precedence is `HIGH_VOLATILITY` > `EXPANSION` > `TREND` > `RANGE` (configurable and validated). Results are frozen, JSON-serializable and carry the thresholds used plus a configuration fingerprint. No confidence score is produced.

---

## Running Verification Checks

Run the full quality gate from the activated `.venv`:

```powershell
# 1. Lint checks (including security S-rules, UTC DTZ-rules, and no-inline-imports)
.\.venv\Scripts\python -m ruff check src tests

# 2. Code formatting check
.\.venv\Scripts\python -m ruff format --check src tests

# 3. Strict static type checking
.\.venv\Scripts\python -m mypy src tests

# 4. Unit tests with branch coverage (enforces >= 90% coverage)
.\.venv\Scripts\python -m pytest --cov=tradingbot --cov-report=term-missing
```

---

## Roadmap Status

See `docs/progress.md` and `docs/master_spec.md` for stage-by-stage acceptance criteria (Stages 0-4 complete; Stage 5 - Strategy Modules is not started and awaits separate approval).
