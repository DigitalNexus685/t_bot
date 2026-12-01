"""Recursive secret and credential redaction for structured logs and tracebacks."""

import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

from pydantic import SecretStr

REDACTED_PLACEHOLDER: Final[str] = "[REDACTED]"
_MIN_REGISTERED_SECRET_LEN: Final[int] = 4

_SENSITIVE_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"api[-_]?key|api[-_]?secret|api[-_]?passphrase|api[-_]?token|"
    r"secret|password|passwd|passphrase|private[-_]?key|"
    r"authorization|auth[-_]?token|access[-_]?token|refresh[-_]?token|bearer|"
    r"(?:^|[-_])token(?:$|[-_])|"
    r"credential|credentials|client[-_]?secret|webhook[-_]?url|dsn"
    r")"
)

_BEARER_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9\-._~+/]+=*")

_INLINE_KV_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b("
    r"api[_-]?key|api[_-]?secret|api[_-]?passphrase|api[_-]?token|"
    r"secret|password|passwd|passphrase|private[_-]?key|"
    r"access[_-]?token|refresh[_-]?token|auth[_-]?token|token|client[_-]?secret"
    r")(\s*[=:]\s*)(['\"]?)([^\s'\",;&]+)\3"
)

_URL_USERINFO_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+:[^/\s@]+)@"
)


def is_sensitive_key(key: str) -> bool:
    """Return True if a mapping/attribute key name denotes sensitive credentials."""
    return bool(_SENSITIVE_KEY_RE.search(key))


class SecretRedactor:
    """Scrubs known secret values, sensitive keys, and credential patterns."""

    def __init__(self, secret_values: Iterable[str] = ()) -> None:
        cleaned = {val for val in secret_values if len(val) >= _MIN_REGISTERED_SECRET_LEN}
        # Replace longer secrets first so partial prefix matches cannot leak suffixes.
        self._literal_secrets: tuple[str, ...] = tuple(sorted(cleaned, key=len, reverse=True))

    def scrub_text(self, text: str) -> str:
        """Scrub literal secrets and inline credential patterns from a string."""
        if not text:
            return text
        scrubbed = text
        for secret in self._literal_secrets:
            if secret in scrubbed:
                scrubbed = scrubbed.replace(secret, REDACTED_PLACEHOLDER)
        scrubbed = _BEARER_RE.sub(rf"\1{REDACTED_PLACEHOLDER}", scrubbed)
        scrubbed = _INLINE_KV_RE.sub(rf"\1\2{REDACTED_PLACEHOLDER}", scrubbed)
        scrubbed = _URL_USERINFO_RE.sub(rf"\1{REDACTED_PLACEHOLDER}@", scrubbed)
        return scrubbed

    def scrub_value(self, value: Any) -> Any:
        """Recursively sanitize strings, SecretStrs, mappings, and collections."""
        if isinstance(value, SecretStr):
            return REDACTED_PLACEHOLDER
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, Mapping):
            sanitized_map: dict[str, Any] = {}
            for raw_key, item in value.items():
                key_str = str(raw_key)
                if is_sensitive_key(key_str):
                    sanitized_map[key_str] = REDACTED_PLACEHOLDER
                else:
                    sanitized_map[key_str] = self.scrub_value(item)
            return sanitized_map
        if isinstance(value, tuple):
            return tuple(self.scrub_value(item) for item in value)
        if isinstance(value, list):
            return [self.scrub_value(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return [self.scrub_value(item) for item in sorted(value, key=repr)]
        return value


_STANDARD_LOG_RECORD_ATTRS: Final[frozenset[str]] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class SecretRedactionFilter(logging.Filter):
    """Logging filter that scrubs messages and custom `LogRecord` attributes in-place."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self._redactor = redactor

    @property
    def redactor(self) -> SecretRedactor:
        """Expose underlying redactor for formatters."""
        return self._redactor

    def filter(self, record: logging.LogRecord) -> bool:
        rendered_message = record.getMessage()
        record.msg = self._redactor.scrub_text(rendered_message)
        record.args = None

        for attr_name in list(record.__dict__.keys()):
            if attr_name in _STANDARD_LOG_RECORD_ATTRS or attr_name.startswith("_"):
                continue
            if is_sensitive_key(attr_name):
                setattr(record, attr_name, REDACTED_PLACEHOLDER)
            else:
                setattr(record, attr_name, self._redactor.scrub_value(getattr(record, attr_name)))
        return True


def extract_extra_fields(record: logging.LogRecord, redactor: SecretRedactor) -> dict[str, Any]:
    """Extract and sanitize user-supplied extra fields from a `LogRecord`."""
    extras: dict[str, Any] = {}
    for attr_name, attr_val in record.__dict__.items():
        if attr_name in _STANDARD_LOG_RECORD_ATTRS or attr_name.startswith("_"):
            continue
        if is_sensitive_key(attr_name):
            extras[attr_name] = REDACTED_PLACEHOLDER
        else:
            extras[attr_name] = redactor.scrub_value(attr_val)
    return extras
