"""Stage 4 Market Regime Detector: deterministic, explainable, rule-based classification.

Descriptive context only. It produces no signals, trade decisions, sizing or orders.
"""

from tradingbot.regime.config import (
    DEFAULT_PRECEDENCE,
    REGIME_MODEL_VERSION,
    RegimeConfig,
    RuleGroup,
    load_regime_config,
)
from tradingbot.regime.detector import classify_regime
from tradingbot.regime.exceptions import RegimeConfigError, RegimeError
from tradingbot.regime.models import (
    BLOCKING_REASONS,
    DataQualityContext,
    RegimeClassification,
    RegimeReason,
    TrendEvidence,
    VolatilityEvidence,
)

__all__ = [
    "BLOCKING_REASONS",
    "DEFAULT_PRECEDENCE",
    "REGIME_MODEL_VERSION",
    "DataQualityContext",
    "RegimeClassification",
    "RegimeConfig",
    "RegimeConfigError",
    "RegimeError",
    "RegimeReason",
    "RuleGroup",
    "TrendEvidence",
    "VolatilityEvidence",
    "classify_regime",
    "load_regime_config",
]
