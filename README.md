# Trading Bot (`tradingbot`)

Modular, systematic, risk-first quantitative trading research and paper-trading platform built in Python 3.12+.

> **Safety Notice**: This repository is currently at **Stage 0 (Project Bootstrap)**.
> - Default runtime mode is **`paper`**.
> - **Live trading (`mode: live` or `risk.live_trading_enabled: true`) is disabled and rejected at validation time.**
> - **Withdrawal permissions (`allow_withdrawals`) are unconditionally prohibited.**
> - No trading strategies, indicators, or exchange execution adapters are active in Stage 0.

---

## Core Design Principles

1. **Risk-First & Fail-Closed**: Invalid configuration, unclosed-candle settings, non-sandbox flags, or attempts to enable live trading fail immediately at startup.
2. **Paper-First Progression**: Research $\rightarrow$ Backtest $\rightarrow$ Walk-Forward Validation $\rightarrow$ Sandbox Adapter $\rightarrow$ Paper Trading. Live readiness is gated behind Stage 14.
3. **Strict Layering**: Strategy modules (future Stage 5) will never place orders, access exchange endpoints, or bypass the standalone risk engine (Stage 7).
4. **Precision & Time Discipline**: Risk and monetary ratios use exact `Decimal` conversion (preventing IEEE-754 float drift). All timestamps are timezone-aware UTC (`Z`), statically enforced via Ruff `DTZ` rules.
5. **Defense-in-Depth Secret Hygiene**: Credentials can only be supplied via environment variables (`TRADINGBOT_API_KEY`, `TRADINGBOT_API_SECRET`, `TRADINGBOT_API_PASSPHRASE`), are rejected if placed in YAML files, are excluded from serialized config outputs, and are recursively redacted from structured logs and tracebacks.

---

## Repository Structure (Stage 0)

```text
t-bot/
├── .cursor/rules/trading-safety.mdc   # Workspace safety & stage-gate rules
├── .github/workflows/ci.yml           # Automated lint, format, mypy, pytest checks
├── config/
│   ├── default.yaml                   # Safe paper-only baseline defaults
│   └── research.yaml                  # Research hypothesis overlay (Spec Section 11)
├── docs/
│   ├── master_spec.md                 # Master Development Specification v1.0
│   └── progress.md                    # Stage tracking & verification evidence
├── src/tradingbot/
│   ├── config/                        # Immutable Pydantic v2 models, YAML+env loader, SHA-256 hash
│   └── logging/                       # UTC JSON structured logging & recursive secret redaction
├── tests/
│   ├── conftest.py                    # Isolated environment & logger fixtures
│   └── unit/                          # Stage 0 unit tests (config, logging, stage boundaries)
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

See `docs/progress.md` and `docs/master_spec.md` for stage-by-stage acceptance criteria (Stage 0 complete; Stage 1 — Domain Architecture & Contracts next).
