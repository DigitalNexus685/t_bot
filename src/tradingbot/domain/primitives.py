"""Precision-safe financial, identifier, and UTC timestamp domain primitives."""

import math
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Annotated, Final

from pydantic import AfterValidator, BeforeValidator, PlainSerializer

_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9]{2,20}(?:[/_:-][A-Z0-9]{2,20})?$")
_IDENTIFIER_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_.:-]{1,63}$")


def parse_exact_decimal(value: object) -> Decimal:
    """Parse numeric scalars into exact finite `Decimal` without binary float drift."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid financial Decimal value.")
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
            raise ValueError(f"Invalid Decimal string: {value!r}") from exc
        if not parsed.is_finite():
            raise ValueError("Decimal value must be finite (NaN and Infinity are prohibited).")
        return parsed
    raise ValueError(f"Unsupported type for Decimal conversion: {type(value).__name__}")


def _require_positive_decimal(value: Decimal) -> Decimal:
    if value <= Decimal("0"):
        raise ValueError(f"Value must be strictly positive (> 0), got {value}.")
    return value


def _require_non_negative_decimal(value: Decimal) -> Decimal:
    if value < Decimal("0"):
        raise ValueError(f"Value must be non-negative (>= 0), got {value}.")
    return value


def parse_utc_datetime(value: object) -> datetime:
    """Require timezone-aware datetime or offset-qualified ISO-8601 string, normalized to UTC."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                "Naive datetime without timezone is prohibited; supply an explicit timezone or UTC."
            )
        return value.astimezone(UTC)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Datetime string cannot be empty.")
        try:
            parsed = datetime.fromisoformat(stripped)
        except ValueError as exc:
            raise ValueError(f"Invalid ISO-8601 datetime string: {value!r}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(
                f"ISO-8601 datetime string {value!r} lacks timezone offset; UTC ('Z') is required."
            )
        return parsed.astimezone(UTC)
    raise ValueError(f"Unsupported datetime input type: {type(value).__name__}")


def _normalize_symbol(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Symbol must be a string, got {type(value).__name__}.")
    normalized = value.strip().upper()
    if not _SYMBOL_RE.match(normalized):
        raise ValueError(f"Invalid market symbol format: {value!r}")
    return normalized


def _normalize_source_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Identifier must be a string, got {type(value).__name__}.")
    normalized = value.strip().lower()
    if not _IDENTIFIER_RE.match(normalized):
        raise ValueError(
            f"Invalid identifier {value!r}; expected 2-64 lowercase alphanumeric/'_.:-' chars."
        )
    return normalized


def _normalize_non_empty_str(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Expected string, got {type(value).__name__}.")
    stripped = value.strip()
    if not stripped:
        raise ValueError("String value cannot be empty or whitespace-only.")
    return stripped


def _parse_decimal_map_input(value: object) -> dict[str, Decimal]:
    if not isinstance(value, Mapping):
        raise ValueError(f"Expected a mapping of feature values, got {type(value).__name__}.")
    converted: dict[str, Decimal] = {}
    for raw_key, raw_val in value.items():
        key = _normalize_non_empty_str(raw_key)
        converted[key] = parse_exact_decimal(raw_val)
    return converted


def _freeze_decimal_map(mapping: Mapping[str, Decimal]) -> Mapping[str, Decimal]:
    return MappingProxyType(dict(mapping))


def _serialize_decimal_map(mapping: Mapping[str, Decimal]) -> dict[str, str]:
    return {key: str(val) for key, val in mapping.items()}


def empty_decimal_map() -> Mapping[str, Decimal]:
    """Return an empty read-only `Mapping[str, Decimal]` default."""
    return MappingProxyType({})


def new_domain_id() -> str:
    """Generate a random UUID4 hex identifier when an explicit ID is not supplied."""
    return uuid.uuid4().hex


ExactDecimal = Annotated[Decimal, BeforeValidator(parse_exact_decimal)]
PositiveDecimal = Annotated[
    Decimal,
    BeforeValidator(parse_exact_decimal),
    AfterValidator(_require_positive_decimal),
]
NonNegativeDecimal = Annotated[
    Decimal,
    BeforeValidator(parse_exact_decimal),
    AfterValidator(_require_non_negative_decimal),
]
UtcDatetime = Annotated[datetime, BeforeValidator(parse_utc_datetime)]
Symbol = Annotated[str, BeforeValidator(_normalize_symbol)]
SourceIdentifier = Annotated[str, BeforeValidator(_normalize_source_id)]
NonEmptyStr = Annotated[str, BeforeValidator(_normalize_non_empty_str)]
FrozenDecimalMap = Annotated[
    Mapping[str, Decimal],
    BeforeValidator(_parse_decimal_map_input),
    AfterValidator(_freeze_decimal_map),
    PlainSerializer(_serialize_decimal_map, when_used="json"),
]
