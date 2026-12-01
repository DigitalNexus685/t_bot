"""Shared pytest fixtures ensuring clean environment and logger isolation."""

import os
from collections.abc import Iterator

import pytest

from tradingbot.logging import reset_logging

_MANAGED_ENV_PREFIXES: tuple[str, ...] = (
    "TRADINGBOT__",
    "TRADINGBOT_API_KEY",
    "TRADINGBOT_API_SECRET",
    "TRADINGBOT_API_PASSPHRASE",
)


@pytest.fixture(autouse=True)
def isolate_environment_and_logging(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Strip any ambient TRADINGBOT_* env vars and reset package loggers around every test."""
    ambient_keys = [env_key for env_key in os.environ if env_key.startswith(_MANAGED_ENV_PREFIXES)]
    for env_key in ambient_keys:
        monkeypatch.delenv(env_key, raising=False)

    reset_logging()
    yield
    reset_logging()
