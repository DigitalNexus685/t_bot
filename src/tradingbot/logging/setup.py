"""Structured UTC JSON logging setup and lifecycle management."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, Final, TextIO

from tradingbot.config.models import AppConfig
from tradingbot.logging.redaction import (
    SecretRedactionFilter,
    SecretRedactor,
    extract_extra_fields,
)

ROOT_PACKAGE_LOGGER_NAME: Final[str] = "tradingbot"


def _format_utc_timestamp(epoch_seconds: float) -> str:
    """Format POSIX timestamp as ISO-8601 UTC with microsecond precision and 'Z' suffix."""
    return datetime.fromtimestamp(epoch_seconds, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class StructuredJsonFormatter(logging.Formatter):
    """Single-line UTC JSON log formatter with defense-in-depth secret redaction."""

    def __init__(
        self,
        *,
        service_name: str,
        mode: str,
        config_hash: str,
        redactor: SecretRedactor,
    ) -> None:
        super().__init__()
        self._service_name = service_name
        self._mode = mode
        self._config_hash = config_hash
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        message = self._redactor.scrub_text(record.getMessage())
        payload: dict[str, Any] = {
            "timestamp": _format_utc_timestamp(record.created),
            "level": record.levelname,
            "service": self._service_name,
            "mode": self._mode,
            "config_hash": self._config_hash,
            "logger": record.name,
            "message": message,
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        extras = extract_extra_fields(record, self._redactor)
        if extras:
            payload["context"] = extras

        if record.exc_info:
            raw_exc = self.formatException(record.exc_info)
            payload["exception"] = self._redactor.scrub_text(raw_exc)
        elif record.exc_text:
            payload["exception"] = self._redactor.scrub_text(record.exc_text)

        if record.stack_info:
            payload["stack_info"] = self._redactor.scrub_text(self.formatStack(record.stack_info))

        return json.dumps(payload, default=str, ensure_ascii=False)


class HumanReadableUtcFormatter(logging.Formatter):
    """Compact UTC text formatter for local debugging while preserving full redaction."""

    def __init__(
        self,
        *,
        service_name: str,
        mode: str,
        config_hash: str,
        redactor: SecretRedactor,
    ) -> None:
        super().__init__()
        self._service_name = service_name
        self._mode = mode
        self._config_hash = config_hash[:12]
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        ts = _format_utc_timestamp(record.created)
        msg = self._redactor.scrub_text(record.getMessage())
        base = (
            f"{ts} [{record.levelname}] {self._service_name}"
            f"[mode={self._mode} cfg={self._config_hash}] {record.name}: {msg}"
        )
        extras = extract_extra_fields(record, self._redactor)
        if extras:
            base = f"{base} | context={json.dumps(extras, default=str)}"
        if record.exc_info:
            exc_str = self._redactor.scrub_text(self.formatException(record.exc_info))
            base = f"{base}\n{exc_str}"
        return base


def reset_logging(logger_name: str = ROOT_PACKAGE_LOGGER_NAME) -> None:
    """Remove handlers and filters managed on the target logger."""
    logger = logging.getLogger(logger_name)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    for log_filter in list(logger.filters):
        logger.removeFilter(log_filter)


def configure_logging(
    config: AppConfig,
    *,
    stream: TextIO | None = None,
    logger_name: str = ROOT_PACKAGE_LOGGER_NAME,
) -> logging.Logger:
    """Configure idempotent, UTC-only, secret-redacting logging from `AppConfig`."""
    reset_logging(logger_name)

    redactor = SecretRedactor(secret_values=config.credentials.secret_values())
    redaction_filter = SecretRedactionFilter(redactor)

    target_stream = sys.stdout if stream is None else stream
    handler = logging.StreamHandler(target_stream)
    handler.setLevel(config.logging.level.value)
    handler.addFilter(redaction_filter)

    formatter: logging.Formatter
    if config.logging.json_output:
        formatter = StructuredJsonFormatter(
            service_name=config.logging.service_name,
            mode=config.mode.value,
            config_hash=config.config_hash,
            redactor=redactor,
        )
    else:
        formatter = HumanReadableUtcFormatter(
            service_name=config.logging.service_name,
            mode=config.mode.value,
            config_hash=config.config_hash,
            redactor=redactor,
        )
    handler.setFormatter(formatter)

    logger = logging.getLogger(logger_name)
    logger.setLevel(config.logging.level.value)
    logger.propagate = False
    logger.addFilter(redaction_filter)
    logger.addHandler(handler)
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a child logger within the `tradingbot` hierarchy."""
    if not name or name == ROOT_PACKAGE_LOGGER_NAME:
        return logging.getLogger(ROOT_PACKAGE_LOGGER_NAME)
    if name.startswith(f"{ROOT_PACKAGE_LOGGER_NAME}."):
        return logging.getLogger(name)
    return logging.getLogger(f"{ROOT_PACKAGE_LOGGER_NAME}.{name}")
