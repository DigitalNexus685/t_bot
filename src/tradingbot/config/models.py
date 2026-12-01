"""Typed, immutable, fail-closed configuration models for Stage 0."""

import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any, Final, assert_never

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from tradingbot.domain import validate_decimal_bounds

ALLOWED_TIMEFRAMES: Final[frozenset[str]] = frozenset(
    {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d", "1w"}
)
_EXCHANGE_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9]{2,20}(?:[/_:-][A-Z0-9]{2,20})?$")


def _parse_exact_decimal(value: object) -> Decimal:
    """Convert configuration scalars to bounded exact Decimal without binary float drift."""
    return validate_decimal_bounds(_parse_decimal_scalar(value))


def _parse_decimal_scalar(value: object) -> Decimal:
    """Convert a configuration scalar to an exact (not yet bounds-checked) Decimal."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid Decimal configuration value.")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Decimal value must be finite (NaN and Infinity are prohibited).")
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Float value must be finite (NaN and Infinity are prohibited).")
        return Decimal(str(value))
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Decimal string cannot be empty.")
        try:
            parsed = Decimal(stripped)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid Decimal value: {value!r}") from exc
        if not parsed.is_finite():
            raise ValueError("Decimal value must be finite (NaN and Infinity are prohibited).")
        return parsed
    raise ValueError(f"Unsupported type for Decimal conversion: {type(value).__name__}")


ExactDecimal = Annotated[Decimal, BeforeValidator(_parse_exact_decimal)]


class BotMode(StrEnum):
    """Operational runtime mode."""

    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"


class MarketType(StrEnum):
    """Supported MVP asset market structure."""

    SPOT = "spot"


class LogLevel(StrEnum):
    """Standard Python logging severity levels."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class MarketConfig(BaseModel):
    """Market universe and candle ingestion rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    exchange: str = "unconfigured"
    market_type: MarketType = MarketType.SPOT
    symbols: tuple[str, ...] = ()
    timeframes: tuple[str, ...] = ("5m", "15m", "1h", "4h")
    require_closed_candles: bool = True

    @field_validator("exchange")
    @classmethod
    def _validate_exchange(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _EXCHANGE_ID_RE.match(normalized):
            raise ValueError(
                "market.exchange must be 2-32 lowercase alphanumeric/underscore/hyphen characters."
            )
        return normalized

    @field_validator("symbols")
    @classmethod
    def _validate_symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized_list: list[str] = []
        seen: set[str] = set()
        for raw in value:
            sym = raw.strip().upper()
            if not _SYMBOL_RE.match(sym):
                raise ValueError(f"Invalid market symbol format: {raw!r}")
            if sym in seen:
                raise ValueError(f"Duplicate symbol in market.symbols: {sym!r}")
            seen.add(sym)
            normalized_list.append(sym)
        return tuple(normalized_list)

    @field_validator("timeframes")
    @classmethod
    def _validate_timeframes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("market.timeframes must contain at least one timeframe.")
        seen: set[str] = set()
        normalized_list: list[str] = []
        for raw in value:
            tf = raw.strip()
            if tf not in ALLOWED_TIMEFRAMES:
                allowed = ", ".join(sorted(ALLOWED_TIMEFRAMES))
                raise ValueError(f"Unsupported timeframe {raw!r}. Allowed: {allowed}")
            if tf in seen:
                raise ValueError(f"Duplicate timeframe in market.timeframes: {tf!r}")
            seen.add(tf)
            normalized_list.append(tf)
        return tuple(normalized_list)

    @field_validator("require_closed_candles")
    @classmethod
    def _enforce_closed_candles(cls, value: bool) -> bool:
        if not value:
            raise ValueError(
                "market.require_closed_candles must be True to prevent intrabar look-ahead leakage."
            )
        return value


class TrendStrategyToggle(BaseModel):
    """Feature flags for trend-following strategy research variants (no logic in Stage 0)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    breakout_enabled: bool = False
    pullback_enabled: bool = False

    @model_validator(mode="after")
    def _validate_variant_selection(self) -> "TrendStrategyToggle":
        if self.enabled and not (self.breakout_enabled or self.pullback_enabled):
            raise ValueError(
                "strategies.trend.enabled is True, so at least one of "
                "breakout_enabled or pullback_enabled must be True."
            )
        return self


class StrategyEnableToggle(BaseModel):
    """Simple strategy enable flag."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False


class StrategiesConfig(BaseModel):
    """High-level strategy enablement flags (implementations deferred to Stage 5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    trend: TrendStrategyToggle = Field(default_factory=TrendStrategyToggle)
    mean_reversion: StrategyEnableToggle = Field(default_factory=StrategyEnableToggle)
    momentum_breakout: StrategyEnableToggle = Field(default_factory=StrategyEnableToggle)


class RiskConfig(BaseModel):
    """Standalone risk budget and safety boundaries (research hypotheses, live disabled)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    risk_fraction: ExactDecimal = Decimal("0.0025")
    max_total_open_risk: ExactDecimal = Decimal("0.02")
    daily_loss_limit: ExactDecimal = Decimal("0.015")
    weekly_loss_limit: ExactDecimal = Decimal("0.04")
    max_drawdown_pause: ExactDecimal = Decimal("0.10")
    max_positions: int = Field(default=3, ge=1, le=50)
    live_trading_enabled: bool = False
    allow_withdrawals: bool = False

    @field_validator("risk_fraction")
    @classmethod
    def _check_risk_fraction(cls, value: Decimal) -> Decimal:
        if value <= Decimal("0") or value > Decimal("0.05"):
            raise ValueError("risk.risk_fraction must be in (0, 0.05].")
        return value

    @field_validator("max_total_open_risk")
    @classmethod
    def _check_max_open_risk(cls, value: Decimal) -> Decimal:
        if value <= Decimal("0") or value > Decimal("0.20"):
            raise ValueError("risk.max_total_open_risk must be in (0, 0.20].")
        return value

    @field_validator("daily_loss_limit")
    @classmethod
    def _check_daily_loss(cls, value: Decimal) -> Decimal:
        if value <= Decimal("0") or value > Decimal("0.20"):
            raise ValueError("risk.daily_loss_limit must be in (0, 0.20].")
        return value

    @field_validator("weekly_loss_limit")
    @classmethod
    def _check_weekly_loss(cls, value: Decimal) -> Decimal:
        if value <= Decimal("0") or value > Decimal("0.40"):
            raise ValueError("risk.weekly_loss_limit must be in (0, 0.40].")
        return value

    @field_validator("max_drawdown_pause")
    @classmethod
    def _check_max_drawdown(cls, value: Decimal) -> Decimal:
        if value <= Decimal("0") or value > Decimal("0.50"):
            raise ValueError("risk.max_drawdown_pause must be in (0, 0.50].")
        return value

    @model_validator(mode="after")
    def _validate_risk_invariants(self) -> "RiskConfig":
        if self.allow_withdrawals:
            raise ValueError("Withdrawal permissions are unconditionally prohibited.")
        if self.live_trading_enabled:
            raise ValueError(
                "Live trading is disabled by default and prohibited until Stage 14 readiness gates."
            )
        if self.risk_fraction > self.max_total_open_risk:
            raise ValueError("risk.risk_fraction cannot exceed risk.max_total_open_risk.")
        if self.daily_loss_limit > self.weekly_loss_limit:
            raise ValueError("risk.daily_loss_limit cannot exceed risk.weekly_loss_limit.")
        if self.weekly_loss_limit > self.max_drawdown_pause:
            raise ValueError("risk.weekly_loss_limit cannot exceed risk.max_drawdown_pause.")
        return self


class ExecutionConfig(BaseModel):
    """Execution guardrails (sandbox-only enforced)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sandbox: bool = True
    max_slippage: ExactDecimal = Decimal("0.002")
    max_spread: ExactDecimal = Decimal("0.0015")
    order_timeout_seconds: int = Field(default=30, ge=1, le=300)

    @field_validator("max_slippage")
    @classmethod
    def _check_max_slippage(cls, value: Decimal) -> Decimal:
        if value < Decimal("0") or value > Decimal("0.05"):
            raise ValueError("execution.max_slippage must be in [0, 0.05].")
        return value

    @field_validator("max_spread")
    @classmethod
    def _check_max_spread(cls, value: Decimal) -> Decimal:
        if value < Decimal("0") or value > Decimal("0.05"):
            raise ValueError("execution.max_spread must be in [0, 0.05].")
        return value

    @field_validator("sandbox")
    @classmethod
    def _enforce_sandbox(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Non-sandbox execution is disabled; execution.sandbox must be True.")
        return value


class LoggingConfig(BaseModel):
    """Structured UTC logging and mandatory secret redaction configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    level: LogLevel = LogLevel.INFO
    json_output: bool = True
    redact_secrets: bool = True
    service_name: str = "tradingbot"

    @field_validator("level", mode="before")
    @classmethod
    def _normalize_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("service_name")
    @classmethod
    def _check_service_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("logging.service_name cannot be empty.")
        return stripped

    @field_validator("redact_secrets")
    @classmethod
    def _enforce_secret_redaction(cls, value: bool) -> bool:
        if not value:
            raise ValueError(
                "Secret redaction cannot be disabled; logging.redact_secrets must be True."
            )
        return value


class CredentialsConfig(BaseModel):
    """Environment-only secret credentials holder. Never loaded from YAML or serialized."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr | None = None
    api_secret: SecretStr | None = None
    api_passphrase: SecretStr | None = None

    @field_validator("api_key", "api_secret", "api_passphrase", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def secret_values(self) -> tuple[str, ...]:
        """Return raw non-empty secret values solely for log-redaction registration."""
        secrets: list[str] = []
        for candidate in (self.api_key, self.api_secret, self.api_passphrase):
            if candidate is not None:
                raw = candidate.get_secret_value()
                if raw:
                    secrets.append(raw)
        return tuple(secrets)


class AppConfig(BaseModel):
    """Root validated application configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: BotMode = BotMode.PAPER
    market: MarketConfig = Field(default_factory=MarketConfig)
    strategies: StrategiesConfig = Field(default_factory=StrategiesConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    credentials: CredentialsConfig = Field(
        default_factory=CredentialsConfig,
        exclude=True,
        repr=False,
    )

    @field_validator("mode", mode="before")
    @classmethod
    def _normalize_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @model_validator(mode="after")
    def _enforce_safety_interlocks(self) -> "AppConfig":
        match self.mode:
            case BotMode.LIVE:
                raise ValueError(
                    "Live trading mode ('live') is disabled by safety policy. "
                    "Use 'paper' or 'backtest'."
                )
            case BotMode.PAPER | BotMode.BACKTEST:
                if self.risk.live_trading_enabled:
                    raise ValueError(
                        "risk.live_trading_enabled must be False when running in "
                        f"{self.mode.value!r} mode."
                    )
                if not self.execution.sandbox:
                    raise ValueError("execution.sandbox must be True.")
            case _ as unreachable:
                assert_never(unreachable)
        return self

    def sanitized_dict(self) -> dict[str, Any]:
        """Return JSON-compatible configuration dictionary with all credentials excluded."""
        data: dict[str, Any] = self.model_dump(mode="json", exclude={"credentials"})
        return data

    @property
    def config_hash(self) -> str:
        """Compute deterministic SHA-256 hex digest of non-secret configuration."""
        canonical = json.dumps(self.sanitized_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
