"""Regime detector exceptions."""


class RegimeError(Exception):
    """Base class for all regime-detector errors."""


class RegimeConfigError(RegimeError):
    """A regime configuration file could not be read or failed validation."""
