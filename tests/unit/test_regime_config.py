"""Stage 4 regime configuration, fingerprint and YAML loader tests."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.regime import (
    DEFAULT_PRECEDENCE,
    REGIME_MODEL_VERSION,
    RegimeConfig,
    RegimeConfigError,
    RuleGroup,
    load_regime_config,
)

EXAMPLE_FILE = Path(__file__).resolve().parents[2] / "config" / "regime.example.yaml"


def make(**overrides: Any) -> RegimeConfig:
    return RegimeConfig(**overrides)


def test_defaults_are_valid_and_documented_hypotheses() -> None:
    config = RegimeConfig()
    assert (config.ema_fast_period, config.ema_mid_period, config.ema_slow_period) == (20, 50, 200)
    assert config.precedence == DEFAULT_PRECEDENCE
    assert config.required_candles == 220
    assert config.min_history_candles >= config.required_candles
    assert config.range_adx_max < config.trend_adx_threshold
    assert config.flat_slope_max < config.min_trend_slope


def test_required_candles_is_the_largest_indicator_requirement() -> None:
    small = make(
        ema_fast_period=5,
        ema_mid_period=10,
        ema_slow_period=30,
        slope_lookback=5,
        min_history_candles=70,
    )
    assert small.required_candles == 65  # atr 14 + 1 + baseline 50 dominates 30 + 5
    assert make(adx_period=100, min_history_candles=400).required_candles == 220
    assert (
        make(baseline_lookback=300, min_history_candles=400).required_candles == 315
    )  # atr 14 + 1 + 300


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ema_fast_period": 50}, "fast < mid < slow"),
        ({"ema_mid_period": 200}, "fast < mid < slow"),
        ({"ema_fast_period": 10, "ema_mid_period": 10}, "fast < mid < slow"),
        ({"trend_adx_threshold": "0"}, "trend_adx_threshold"),
        ({"trend_adx_threshold": "100"}, "trend_adx_threshold"),
        ({"trend_adx_threshold": "-5"}, "trend_adx_threshold"),
        ({"range_adx_max": "-1"}, "range_adx_max"),
        ({"range_adx_max": "25"}, "strictly below trend_adx_threshold"),
        ({"range_adx_max": "30"}, "strictly below trend_adx_threshold"),
        ({"min_trend_slope": "0"}, "min_trend_slope"),
        ({"min_trend_slope": "1.01"}, "min_trend_slope"),
        ({"flat_slope_max": "-0.1"}, "flat_slope_max"),
        ({"flat_slope_max": "0.002"}, "flat_slope_max must be strictly below"),
        ({"flat_slope_max": "0.5"}, "flat_slope_max must be strictly below"),
        ({"max_ema_spread": "0"}, "max_ema_spread"),
        ({"max_ema_spread": "1.5"}, "max_ema_spread"),
        ({"expansion_ratio": "1"}, "expansion_ratio"),
        ({"expansion_ratio": "0.9"}, "expansion_ratio"),
        ({"expansion_ratio": "10.01"}, "expansion_ratio"),
        ({"high_volatility_atr_fraction": "0"}, "high_volatility_atr_fraction"),
        ({"high_volatility_atr_fraction": "1.01"}, "high_volatility_atr_fraction"),
        ({"min_history_candles": 219}, "below the 220 candles required"),
        (
            {"adx_period": 150, "min_history_candles": 250},
            "below the 300 candles required",
        ),
        (
            {"precedence": (RuleGroup.TREND, RuleGroup.RANGE, RuleGroup.EXPANSION)},
            "exactly once",
        ),
        (
            {
                "precedence": (
                    RuleGroup.TREND,
                    RuleGroup.TREND,
                    RuleGroup.RANGE,
                    RuleGroup.EXPANSION,
                )
            },
            "exactly once",
        ),
        (
            {
                "precedence": (
                    RuleGroup.RANGE,
                    RuleGroup.HIGH_VOLATILITY,
                    RuleGroup.EXPANSION,
                    RuleGroup.TREND,
                )
            },
            "TREND before RANGE",
        ),
        ({"precedence": ()}, "exactly once"),
        ({"precedence": ("HIGH_VOLATILITY", "UNKNOWN", "TREND", "RANGE")}, "precedence"),
    ],
)
def test_contradictory_or_nonsensical_configs_are_rejected(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        make(**overrides)


@pytest.mark.parametrize("field", ["ema_fast_period", "ema_mid_period", "adx_period"])
@pytest.mark.parametrize("bad", [0, 1, -3, 1001, 20.0, "20", True, None])
def test_periods_are_strict_bounded_integers(field: str, bad: object) -> None:
    with pytest.raises(ValidationError):
        make(**{field: bad})


@pytest.mark.parametrize("field", ["slope_lookback", "atr_period"])
@pytest.mark.parametrize("bad", [0, -1, 1001, 5.0, "5", True])
def test_short_periods_are_strict_bounded_integers(field: str, bad: object) -> None:
    with pytest.raises(ValidationError):
        make(**{field: bad})


def test_period_bounds_and_minimum_history_cap() -> None:
    assert make(slope_lookback=1, atr_period=1).slope_lookback == 1
    with pytest.raises(ValidationError):
        make(min_history_candles=5001)
    assert make(ema_slow_period=1000, min_history_candles=1100).ema_slow_period == 1000


@pytest.mark.parametrize(
    "field",
    [
        "trend_adx_threshold",
        "min_trend_slope",
        "max_ema_spread",
        "expansion_ratio",
        "high_volatility_atr_fraction",
    ],
)
@pytest.mark.parametrize("bad", ["NaN", "Infinity", "1e999999", "abc", True, None])
def test_decimal_thresholds_reject_pathological_values(field: str, bad: object) -> None:
    with pytest.raises(ValidationError):
        make(**{field: bad})


def test_thresholds_accept_strings_ints_and_decimals_exactly() -> None:
    config = make(trend_adx_threshold=30, min_trend_slope="0.0030", expansion_ratio=Decimal("2.5"))
    assert config.trend_adx_threshold == Decimal(30)
    assert config.min_trend_slope == Decimal("0.0030")
    assert isinstance(config.expansion_ratio, Decimal)


def test_valid_precedence_permutations_are_accepted() -> None:
    swapped = (RuleGroup.EXPANSION, RuleGroup.HIGH_VOLATILITY, RuleGroup.TREND, RuleGroup.RANGE)
    assert make(precedence=swapped).precedence == swapped
    trend_first = (RuleGroup.TREND, RuleGroup.RANGE, RuleGroup.HIGH_VOLATILITY, RuleGroup.EXPANSION)
    assert make(precedence=trend_first).precedence == trend_first


def test_config_rejects_unknown_and_credential_like_keys() -> None:
    with pytest.raises(ValidationError):
        make(api_key="secret")
    with pytest.raises(ValidationError):
        make(skip_data_quality_checks=True)


def test_config_is_frozen() -> None:
    with pytest.raises(ValidationError):
        RegimeConfig().expansion_ratio = Decimal(3)  # type: ignore[misc]


# --------------------------------------------------------------------------- fingerprint


def test_fingerprint_is_stable_hex_sha256() -> None:
    fingerprint = RegimeConfig().fingerprint()
    assert len(fingerprint) == 64
    int(fingerprint, 16)
    assert fingerprint == RegimeConfig().fingerprint()
    assert (
        fingerprint
        == RegimeConfig.model_validate_json(RegimeConfig().model_dump_json()).fingerprint()
    )


def test_fingerprint_ignores_numerically_equal_representations() -> None:
    assert (
        make(min_trend_slope="0.002").fingerprint() == make(min_trend_slope="0.0020").fingerprint()
    )
    assert (
        make(trend_adx_threshold=25).fingerprint() == make(trend_adx_threshold="25.0").fingerprint()
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"ema_slow_period": 201},
        {"slope_lookback": 21},
        {"trend_adx_threshold": "26"},
        {"expansion_ratio": "1.6"},
        {"high_volatility_atr_fraction": "0.031"},
        {"min_history_candles": 401},
        {
            "precedence": (
                RuleGroup.EXPANSION,
                RuleGroup.HIGH_VOLATILITY,
                RuleGroup.TREND,
                RuleGroup.RANGE,
            )
        },
    ],
)
def test_fingerprint_changes_with_any_parameter(overrides: dict[str, Any]) -> None:
    assert make(**overrides).fingerprint() != RegimeConfig().fingerprint()


def test_model_version_is_part_of_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    before = RegimeConfig().fingerprint()
    monkeypatch.setattr("tradingbot.regime.config.REGIME_MODEL_VERSION", "regime-rules-v2")
    assert RegimeConfig().fingerprint() != before
    assert REGIME_MODEL_VERSION == "regime-rules-v1"


# --------------------------------------------------------------------------- YAML loader


def test_example_file_loads_and_matches_defaults() -> None:
    assert load_regime_config(EXAMPLE_FILE) == RegimeConfig()


def test_loader_applies_overrides_from_yaml(tmp_path: Path) -> None:
    path = tmp_path / "regime.yaml"
    path.write_text(
        'regime:\n  trend_adx_threshold: "30"\n  expansion_ratio: 2.5\n'
        "  precedence: [EXPANSION, HIGH_VOLATILITY, TREND, RANGE]\n",
        encoding="utf-8",
    )
    config = load_regime_config(path)
    assert config.trend_adx_threshold == Decimal(30)
    assert config.expansion_ratio == Decimal("2.5")
    assert config.precedence[0] is RuleGroup.EXPANSION


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "top-level 'regime' mapping"),
        ("- a\n- b\n", "top-level 'regime' mapping"),
        ("regime: {}\nother: 1\n", "top-level 'regime' mapping"),
        ("regime: [1, 2]\n", "must be a mapping"),
        ("regime:\n  api_key: x\n", "api_key"),
        ("regime:\n  range_adx_max: '40'\n", "strictly below trend_adx_threshold"),
        ("regime:\n  ema_fast_period: 'abc'\n", "ema_fast_period"),
        ("regime: [unclosed\n", "Failed to read"),
    ],
)
def test_loader_rejects_invalid_files(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "regime.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(RegimeConfigError, match=message):
        load_regime_config(path)


def test_loader_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(RegimeConfigError, match="Failed to read"):
        load_regime_config(tmp_path / "missing.yaml")


def test_empty_regime_section_yields_defaults(tmp_path: Path) -> None:
    path = tmp_path / "regime.yaml"
    path.write_text("regime: {}\n", encoding="utf-8")
    assert load_regime_config(path) == RegimeConfig()
