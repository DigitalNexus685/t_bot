"""Stage 4 result-model invariants and reason-code vocabulary tests."""

from typing import Any

import pytest
from pydantic import ValidationError

from tradingbot.domain import Regime
from tradingbot.regime import (
    BLOCKING_REASONS,
    RegimeClassification,
    RegimeConfig,
    RegimeReason,
    TrendEvidence,
    VolatilityEvidence,
    classify_regime,
)
from unit import regime_support as rs


def _payload(rows: list[rs.Row]) -> dict[str, Any]:
    result = classify_regime(rs.snapshot_from_rows(rows))
    return result.model_dump(mode="json")


@pytest.fixture(scope="module")
def uptrend() -> dict[str, Any]:
    return _payload(rs.uptrend_rows())


@pytest.fixture(scope="module")
def unknown() -> dict[str, Any]:
    return _payload(rs.uptrend_rows(10))


def test_valid_payloads_round_trip(uptrend: dict[str, Any], unknown: dict[str, Any]) -> None:
    assert RegimeClassification.model_validate(uptrend).regime is Regime.UPTREND
    assert RegimeClassification.model_validate(unknown).regime is Regime.UNKNOWN


def test_reason_code_vocabulary_is_stable_and_self_describing() -> None:
    assert {reason.value for reason in RegimeReason} == {
        "DATA_QUALITY_REJECTED",
        "INSUFFICIENT_HISTORY",
        "INDICATOR_UNAVAILABLE",
        "VOLATILITY_ABOVE_THRESHOLD",
        "VOLATILITY_EXPANDING",
        "VOLATILITY_WITHIN_LIMITS",
        "TREND_ALIGNMENT_CONFIRMED",
        "TREND_STRENGTH_SUFFICIENT",
        "TREND_STRENGTH_WEAK",
        "TREND_STRENGTH_INDETERMINATE",
        "CONFLICTING_EVIDENCE",
        "RANGE_CONDITIONS_MET",
        "NO_REGIME_RULE_MATCHED",
    }
    assert all(reason.name == reason.value for reason in RegimeReason)
    assert RegimeReason.__doc__ is not None
    for reason in RegimeReason:
        assert reason.value in RegimeReason.__doc__, f"{reason.value} is undocumented"


def test_blocking_reasons_are_the_unknown_only_codes() -> None:
    assert {
        RegimeReason.DATA_QUALITY_REJECTED,
        RegimeReason.INSUFFICIENT_HISTORY,
        RegimeReason.INDICATOR_UNAVAILABLE,
        RegimeReason.TREND_STRENGTH_INDETERMINATE,
        RegimeReason.CONFLICTING_EVIDENCE,
        RegimeReason.NO_REGIME_RULE_MATCHED,
    } == BLOCKING_REASONS


def test_tampered_fingerprint_is_rejected(uptrend: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="does not match thresholds"):
        RegimeClassification.model_validate({**uptrend, "config_fingerprint": "0" * 64})


def test_fingerprint_must_be_sha256_hex(uptrend: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RegimeClassification.model_validate({**uptrend, "config_fingerprint": "abc"})


def test_thresholds_changes_require_a_matching_fingerprint(uptrend: dict[str, Any]) -> None:
    other = RegimeConfig(trend_adx_threshold="30")
    with pytest.raises(ValidationError, match="does not match thresholds"):
        RegimeClassification.model_validate(
            {**uptrend, "thresholds": other.model_dump(mode="json")}
        )
    consistent = {
        **uptrend,
        "thresholds": other.model_dump(mode="json"),
        "config_fingerprint": other.fingerprint(),
    }
    assert RegimeClassification.model_validate(consistent).thresholds == other


def test_reasons_must_be_present_and_unique(uptrend: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RegimeClassification.model_validate({**uptrend, "reasons": []})
    with pytest.raises(ValidationError, match="duplicates"):
        RegimeClassification.model_validate(
            {**uptrend, "reasons": ["TREND_ALIGNMENT_CONFIRMED", "TREND_ALIGNMENT_CONFIRMED"]}
        )
    with pytest.raises(ValidationError):
        RegimeClassification.model_validate({**uptrend, "reasons": ["MADE_UP_REASON"]})


def test_unknown_requires_a_blocking_reason(unknown: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="requires at least one blocking reason"):
        RegimeClassification.model_validate({**unknown, "reasons": ["VOLATILITY_WITHIN_LIMITS"]})


def test_classified_regime_cannot_carry_blocking_reasons(uptrend: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="cannot carry blocking reasons"):
        RegimeClassification.model_validate(
            {**uptrend, "reasons": ["TREND_ALIGNMENT_CONFIRMED", "CONFLICTING_EVIDENCE"]}
        )


def test_classified_regime_requires_decision_ready_data(uptrend: dict[str, Any]) -> None:
    data_quality = {**uptrend["data_quality"], "decision_ready": False}
    with pytest.raises(ValidationError, match="requires decision-ready data"):
        RegimeClassification.model_validate({**uptrend, "data_quality": data_quality})


@pytest.mark.parametrize(
    "overrides",
    [
        {"trend_evidence": "DOWN"},  # UPTREND requires UP
        {"trend_evidence": "NONE"},
        {"trend_evidence": "UNAVAILABLE"},
        {"volatility_evidence": "UNAVAILABLE"},
    ],
)
def test_evidence_must_be_consistent_with_the_regime(
    uptrend: dict[str, Any], overrides: dict[str, str]
) -> None:
    with pytest.raises(ValidationError):
        RegimeClassification.model_validate({**uptrend, **overrides})


def test_data_unavailable_results_must_report_unavailable_evidence(
    unknown: dict[str, Any],
) -> None:
    assert unknown["trend_evidence"] == TrendEvidence.UNAVAILABLE.value
    assert unknown["volatility_evidence"] == VolatilityEvidence.UNAVAILABLE.value
    with pytest.raises(ValidationError, match="UNAVAILABLE evidence"):
        RegimeClassification.model_validate({**unknown, "trend_evidence": "NONE"})


def test_high_volatility_and_expansion_require_matching_volatility_evidence() -> None:
    high = _payload(rs.high_volatility_rows())
    with pytest.raises(ValidationError, match="inconsistent with regime"):
        RegimeClassification.model_validate({**high, "volatility_evidence": "NORMAL"})
    expansion = _payload(rs.expansion_rows())
    with pytest.raises(ValidationError, match="inconsistent with regime"):
        RegimeClassification.model_validate({**expansion, "volatility_evidence": "NORMAL"})


def test_downtrend_requires_down_evidence() -> None:
    down = _payload(rs.downtrend_rows())
    with pytest.raises(ValidationError, match="inconsistent with regime"):
        RegimeClassification.model_validate({**down, "trend_evidence": "UP"})


def test_look_ahead_in_the_result_is_rejected(uptrend: dict[str, Any]) -> None:
    later = "2099-01-01T00:00:00Z"
    with pytest.raises(ValidationError, match="look-ahead"):
        RegimeClassification.model_validate({**uptrend, "latest_candle_close_time": later})


def test_naive_timestamps_are_rejected(uptrend: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RegimeClassification.model_validate({**uptrend, "as_of": "2026-01-15T12:00:00"})


def test_unknown_keys_are_rejected(uptrend: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RegimeClassification.model_validate({**uptrend, "confidence": "0.93"})


def test_no_confidence_field_exists() -> None:
    assert "confidence" not in RegimeClassification.model_fields
    assert "score" not in RegimeClassification.model_fields
