"""Comprehensive unit tests for Stage 0 typed configuration and safety interlocks."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.config import (
    AppConfig,
    BotMode,
    ConfigurationError,
    ExecutionConfig,
    LoggingConfig,
    LogLevel,
    MarketConfig,
    MarketType,
    RiskConfig,
    load_config,
)


def test_builtin_defaults_are_paper_first_and_safe() -> None:
    cfg = AppConfig()
    assert cfg.mode is BotMode.PAPER
    assert cfg.market.market_type is MarketType.SPOT
    assert cfg.market.require_closed_candles is True
    assert cfg.risk.live_trading_enabled is False
    assert cfg.risk.allow_withdrawals is False
    assert cfg.execution.sandbox is True
    assert cfg.logging.redact_secrets is True
    assert cfg.logging.json_output is True
    assert cfg.risk.risk_fraction == Decimal("0.0025")


def test_load_default_and_research_yaml_files() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    default_cfg = load_config()
    research_cfg = load_config(
        repo_root / "config" / "research.yaml",
        base_config_path=repo_root / "config" / "default.yaml",
    )

    assert default_cfg.mode is BotMode.PAPER
    assert default_cfg.strategies.trend.enabled is False
    assert default_cfg.risk.risk_fraction == Decimal("0.0025")

    assert research_cfg.mode is BotMode.PAPER
    assert research_cfg.strategies.trend.enabled is True
    assert research_cfg.strategies.trend.breakout_enabled is True
    assert research_cfg.strategies.mean_reversion.enabled is True
    assert research_cfg.risk.risk_fraction == Decimal("0.005")
    assert default_cfg.config_hash != research_cfg.config_hash


def test_unquoted_yaml_floats_and_ints_convert_to_exact_decimal(tmp_path: Path) -> None:
    yaml_file = tmp_path / "unquoted.yaml"
    yaml_file.write_text(
        "mode: backtest\n"
        "risk:\n"
        "  risk_fraction: 0.005\n"
        "  max_total_open_risk: 0.02\n"
        "  daily_loss_limit: 0.015\n"
        "  weekly_loss_limit: 0.04\n"
        "  max_drawdown_pause: 0.1\n"
        "execution:\n"
        "  max_slippage: 0\n"
        "  max_spread: 0.001\n",
        encoding="utf-8",
    )
    cfg = load_config(yaml_file, use_default_base=False)
    assert cfg.mode is BotMode.BACKTEST
    assert cfg.risk.risk_fraction == Decimal("0.005")
    assert str(cfg.risk.risk_fraction) == "0.005"
    assert cfg.execution.max_slippage == Decimal("0")


@pytest.mark.parametrize(
    ("yaml_snippet", "expected_fragment"),
    [
        ("mode: live\n", "Live trading mode"),
        ("risk:\n  live_trading_enabled: true\n", "Live trading is disabled"),
        ("risk:\n  allow_withdrawals: true\n", "Withdrawal permissions"),
        ("execution:\n  sandbox: false\n", "Non-sandbox execution is disabled"),
        ("logging:\n  redact_secrets: false\n", "Secret redaction cannot be disabled"),
        ("market:\n  require_closed_candles: false\n", "require_closed_candles must be True"),
    ],
)
def test_safety_interlocks_fail_closed(
    tmp_path: Path,
    yaml_snippet: str,
    expected_fragment: str,
) -> None:
    bad_yaml = tmp_path / "unsafe.yaml"
    bad_yaml.write_text(yaml_snippet, encoding="utf-8")
    with pytest.raises(ConfigurationError, match=expected_fragment):
        load_config(bad_yaml, use_default_base=False)


@pytest.mark.parametrize(
    ("risk_kwargs", "error_match"),
    [
        (
            {"risk_fraction": "0.03", "max_total_open_risk": "0.02"},
            "risk_fraction cannot exceed",
        ),
        (
            {"daily_loss_limit": "0.05", "weekly_loss_limit": "0.04"},
            "daily_loss_limit cannot exceed",
        ),
        (
            {"weekly_loss_limit": "0.15", "max_drawdown_pause": "0.10"},
            "weekly_loss_limit cannot exceed",
        ),
        ({"risk_fraction": "0"}, "must be in \\(0, 0.05\\]"),
        ({"risk_fraction": "-0.001"}, "must be in \\(0, 0.05\\]"),
        ({"max_total_open_risk": "0.25"}, "must be in \\(0, 0.20\\]"),
        ({"daily_loss_limit": "0.25"}, "must be in \\(0, 0.20\\]"),
        ({"weekly_loss_limit": "0.45"}, "must be in \\(0, 0.40\\]"),
        ({"max_drawdown_pause": "0.55"}, "must be in \\(0, 0.50\\]"),
        ({"risk_fraction": Decimal("NaN")}, "must be finite"),
        ({"risk_fraction": "NaN"}, "must be finite"),
        ({"risk_fraction": float("inf")}, "must be finite"),
        ({"risk_fraction": ""}, "cannot be empty"),
        ({"risk_fraction": "not-a-number"}, "Invalid Decimal value"),
        ({"risk_fraction": ["bad"]}, "Unsupported type for Decimal"),
        ({"risk_fraction": True}, "Boolean is not a valid Decimal"),
        ({"max_positions": 0}, "greater than or equal to 1"),
    ],
)
def test_risk_bounds_and_decimal_invariants(
    risk_kwargs: dict[str, Any],
    error_match: str,
) -> None:
    with pytest.raises(ValidationError, match=error_match):
        RiskConfig(**risk_kwargs)


def test_execution_and_logging_model_validation_boundaries() -> None:
    with pytest.raises(ValidationError, match="max_slippage"):
        ExecutionConfig(max_slippage=Decimal("0.10"))
    with pytest.raises(ValidationError, match="max_spread"):
        ExecutionConfig(max_spread=Decimal("-0.001"))
    with pytest.raises(ValidationError, match="service_name cannot be empty"):
        LoggingConfig(service_name="   ")


def test_market_config_validation_boundaries() -> None:
    with pytest.raises(ValidationError, match=r"market\.exchange"):
        MarketConfig(exchange="!")
    with pytest.raises(ValidationError, match="Invalid market symbol"):
        MarketConfig(symbols=("BAD SYMBOL!",))
    with pytest.raises(ValidationError, match="at least one timeframe"):
        MarketConfig(timeframes=())
    with pytest.raises(ValidationError, match="Duplicate timeframe"):
        MarketConfig(timeframes=("5m", "5m"))


def test_unknown_yaml_keys_are_rejected(tmp_path: Path) -> None:
    typo_yaml = tmp_path / "typo.yaml"
    typo_yaml.write_text("risk:\n  max_positionz: 5\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="max_positionz"):
        load_config(typo_yaml, use_default_base=False)


@pytest.mark.parametrize(
    "secret_yaml",
    [
        "api_key: super-secret-key\n",
        "credentials:\n  api_secret: hidden\n",
        "execution:\n  private_key: abcdef\n",
        "nested_list:\n  - api_token: tok123\n",
    ],
)
def test_secrets_inside_yaml_are_strictly_rejected(
    tmp_path: Path,
    secret_yaml: str,
) -> None:
    yaml_path = tmp_path / "with_secret.yaml"
    yaml_path.write_text(secret_yaml, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Forbidden secret key"):
        load_config(yaml_path, use_default_base=False)


def test_environment_overrides_dotenv_and_secret_isolation(tmp_path: Path) -> None:
    fake_key = "ak_test_9988776655"
    fake_secret = "sk_test_super_secret_value_12345"
    dotenv_file = tmp_path / ".env.test"
    dotenv_file.write_text(
        f"TRADINGBOT_API_KEY={fake_key}\nTRADINGBOT__MODE=paper\n",
        encoding="utf-8",
    )

    env = {
        "TRADINGBOT__MODE": "backtest",
        "TRADINGBOT__MARKET__EXCHANGE": "binance",
        "TRADINGBOT__MARKET__SYMBOLS": '["btc/usdt", "eth/usdt"]',
        "TRADINGBOT__LOGGING__LEVEL": "debug",
        "TRADINGBOT__LOGGING__JSON_OUTPUT": "true",
        "TRADINGBOT__RISK__MAX_POSITIONS": "4",
        "TRADINGBOT_API_SECRET": fake_secret,
        "TRADINGBOT_API_PASSPHRASE": "   ",
    }

    cfg = load_config(environ=env, env_file=dotenv_file, use_default_base=False)
    assert cfg.mode is BotMode.BACKTEST
    assert cfg.market.exchange == "binance"
    assert cfg.market.symbols == ("BTC/USDT", "ETH/USDT")
    assert cfg.logging.level is LogLevel.DEBUG
    assert cfg.risk.max_positions == 4

    assert cfg.credentials.api_passphrase is None
    assert cfg.credentials.secret_values() == (fake_key, fake_secret)

    assert fake_key not in repr(cfg)
    assert fake_secret not in repr(cfg)
    assert fake_key not in str(cfg.sanitized_dict())
    assert fake_secret not in str(cfg.sanitized_dict())

    cfg_without_creds = load_config(
        environ={k: v for k, v in env.items() if k.startswith("TRADINGBOT__")},
        use_default_base=False,
    )
    assert cfg.config_hash == cfg_without_creds.config_hash


def test_missing_env_file_and_nested_env_secret_override_are_blocked(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Environment file does not exist"):
        load_config(env_file=tmp_path / "missing.env", use_default_base=False)

    env = {"TRADINGBOT__CREDENTIALS__API_KEY": "leaked"}
    with pytest.raises(ConfigurationError, match="Credential environment variable"):
        load_config(environ=env, use_default_base=False)


def test_market_and_strategy_validation_edge_cases(tmp_path: Path) -> None:
    empty_yaml = tmp_path / "empty.yaml"
    empty_yaml.write_text("# comment only\n", encoding="utf-8")
    empty_cfg = load_config(empty_yaml, use_default_base=False)
    assert empty_cfg.mode is BotMode.PAPER

    dup_sym_yaml = tmp_path / "dup_sym.yaml"
    dup_sym_yaml.write_text('market:\n  symbols: ["BTC/USDT", "btc/usdt"]\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Duplicate symbol"):
        load_config(dup_sym_yaml, use_default_base=False)

    bad_tf_yaml = tmp_path / "bad_tf.yaml"
    bad_tf_yaml.write_text('market:\n  timeframes: ["7m"]\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Unsupported timeframe"):
        load_config(bad_tf_yaml, use_default_base=False)

    bad_trend_yaml = tmp_path / "bad_trend.yaml"
    bad_trend_yaml.write_text(
        "strategies:\n"
        "  trend:\n"
        "    enabled: true\n"
        "    breakout_enabled: false\n"
        "    pullback_enabled: false\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="breakout_enabled or pullback_enabled"):
        load_config(bad_trend_yaml, use_default_base=False)


def test_missing_and_non_mapping_yaml_files_raise_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="does not exist"):
        load_config(tmp_path / "nonexistent.yaml", use_default_base=False)

    list_yaml = tmp_path / "list.yaml"
    list_yaml.write_text("- item1\n- item2\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="must be a mapping"):
        load_config(list_yaml, use_default_base=False)

    broken_yaml = tmp_path / "broken.yaml"
    broken_yaml.write_text("mode: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Failed to read YAML"):
        load_config(broken_yaml, use_default_base=False)


def test_config_models_are_immutable() -> None:
    cfg = AppConfig()
    with pytest.raises(ValidationError):
        cfg.mode = BotMode.BACKTEST  # type: ignore[misc]
