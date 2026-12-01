"""Precision-safe financial, identifier, and UTC timestamp domain primitives."""

import math
import re
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    Underflow,
)
from types import MappingProxyType
from typing import Annotated, Final, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    model_validator,
)

from tradingbot.domain.exceptions import DecimalBoundsError

_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9]{2,20}(?:[/_:-][A-Z0-9]{2,20})?$")
_IDENTIFIER_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_.:-]{1,63}$")
_MAX_ERROR_ECHO_CHARS: Final[int] = 24


class DecimalLimits(BaseModel):
    """Configurable bounds for exact financial `Decimal` values.

    Bounds use SQL-style `DECIMAL(precision, scale)` semantics on the *normalized* value
    (trailing zeros do not count), so they constrain digits rather than magnitude:

    - `max_scale`: maximum number of decimal places.
    - `max_precision - max_scale`: maximum number of integer digits.
    - `max_input_length`: hard cap on raw input size (characters of a string, digits of a
      `Decimal`) and on raw exponent magnitude, applied before any other work so that
      pathological inputs such as `1e999999` are rejected cheaply.

    Digit-based limits avoid arbitrary universal price/volume caps: sub-cent meme-coin
    prices and trillion-unit volumes both fit the defaults, while pathological exponents
    do not. Narrower per-dataset limits may be configured, but never wider than
    `DEFAULT_DECIMAL_LIMITS`, which is the domain's hard ceiling.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_precision: int = Field(default=36, ge=1, le=64)
    max_scale: int = Field(default=18, ge=0, le=64)
    max_input_length: int = Field(default=128, ge=8, le=512)

    @model_validator(mode="after")
    def _validate_scale_within_precision(self) -> Self:
        if self.max_scale > self.max_precision:
            raise ValueError("max_scale cannot exceed max_precision.")
        return self

    @property
    def max_integer_digits(self) -> int:
        """Maximum number of digits left of the decimal point."""
        return self.max_precision - self.max_scale

    def require_within(self, ceiling: "DecimalLimits") -> Self:
        """Raise `ValueError` if any bound is wider than the given ceiling."""
        if (
            self.max_integer_digits > ceiling.max_integer_digits
            or self.max_scale > ceiling.max_scale
            or self.max_input_length > ceiling.max_input_length
        ):
            raise ValueError(
                "Decimal limits cannot be wider than the domain ceiling "
                f"(max {ceiling.max_integer_digits} integer digits, {ceiling.max_scale} decimal "
                f"places, {ceiling.max_input_length} input characters)."
            )
        return self


DEFAULT_DECIMAL_LIMITS: Final[DecimalLimits] = DecimalLimits()
"""Domain-wide hard ceiling: up to 18 integer digits and 18 decimal places (36 significant)."""


def _echo(value: object) -> str:
    """Return a short, safe description of an input for error messages."""
    if isinstance(value, str):
        text = value if len(value) <= _MAX_ERROR_ECHO_CHARS else value[:_MAX_ERROR_ECHO_CHARS]
        suffix = "..." if len(value) > _MAX_ERROR_ECHO_CHARS else ""
        return repr(text + suffix)
    return f"<{type(value).__name__}>"


def validate_decimal_bounds(
    value: Decimal, limits: DecimalLimits = DEFAULT_DECIMAL_LIMITS
) -> Decimal:
    """Reject finite decimals whose size, exponent, scale or precision exceed `limits`.

    The value is returned unchanged (exact representation preserved). Only `as_tuple()` is
    inspected, so no arithmetic (and no context rounding) is involved. Error messages never
    echo the offending value.
    """
    _sign, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        raise DecimalBoundsError("Decimal value must be finite (NaN and Infinity are prohibited).")
    if len(digits) > limits.max_input_length:
        raise DecimalBoundsError(
            f"Decimal has {len(digits)} digits; the input limit is {limits.max_input_length}."
        )
    if abs(exponent) > limits.max_input_length:
        raise DecimalBoundsError(
            f"Decimal exponent magnitude exceeds the limit of {limits.max_input_length}."
        )
    if not any(digits):
        return value
    significant = len(digits)
    normalized_exponent = exponent
    while significant > 1 and digits[significant - 1] == 0:
        significant -= 1
        normalized_exponent += 1
    scale = max(0, -normalized_exponent)
    integer_digits = max(0, significant + normalized_exponent)
    if scale > limits.max_scale:
        raise DecimalBoundsError(
            f"Decimal scale of {scale} exceeds the maximum of {limits.max_scale} decimal places."
        )
    if integer_digits > limits.max_integer_digits:
        raise DecimalBoundsError(
            f"Decimal integer part has {integer_digits} digits, exceeding the maximum of "
            f"{limits.max_integer_digits} (precision {limits.max_precision}, "
            f"scale {limits.max_scale})."
        )
    return value


def parse_exact_decimal(value: object, limits: DecimalLimits = DEFAULT_DECIMAL_LIMITS) -> Decimal:
    """Parse numeric scalars into a bounded, exact, finite `Decimal` without float drift.

    Raises `ValueError` (`DecimalBoundsError` for size/exponent/scale/precision violations).
    Inputs are size-checked before conversion where possible, and error messages never echo
    more than a short prefix of string inputs.
    """
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid financial Decimal value.")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Decimal value must be finite (NaN and Infinity are prohibited).")
        return validate_decimal_bounds(value, limits)
    if isinstance(value, int):
        if abs(value) >= 10**limits.max_integer_digits:
            raise DecimalBoundsError(
                f"Integer exceeds the maximum of {limits.max_integer_digits} integer digits."
            )
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Float value must be finite (NaN and Infinity are prohibited).")
        return validate_decimal_bounds(Decimal(str(value)), limits)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Decimal string cannot be empty.")
        if len(stripped) > limits.max_input_length:
            raise DecimalBoundsError(
                f"Decimal string is longer than the limit of {limits.max_input_length} characters."
            )
        try:
            parsed = Decimal(stripped)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid Decimal string: {_echo(value)}") from exc
        if not parsed.is_finite():
            raise ValueError("Decimal value must be finite (NaN and Infinity are prohibited).")
        return validate_decimal_bounds(parsed, limits)
    raise ValueError(f"Unsupported type for Decimal conversion: {type(value).__name__}")


def _financial_context() -> Context:
    """Fresh arithmetic context: 80 digits (exact for products of two bounded values), and
    every inexact, overflowing, underflowing or invalid result raises instead of rounding.
    """
    return Context(
        prec=80,
        rounding=ROUND_HALF_EVEN,
        Emin=-999,
        Emax=999,
        traps=[InvalidOperation, DivisionByZero, Overflow, Underflow, Inexact],
    )


def exact_add(
    left: Decimal, right: Decimal, limits: DecimalLimits = DEFAULT_DECIMAL_LIMITS
) -> Decimal:
    """Add two decimals exactly; raise `DecimalBoundsError` if inexact or out of bounds."""
    try:
        result = _financial_context().add(left, right)
    except ArithmeticError as exc:
        raise DecimalBoundsError("Decimal addition cannot be represented exactly.") from exc
    return validate_decimal_bounds(result, limits)


def exact_sum(values: Iterable[Decimal], limits: DecimalLimits = DEFAULT_DECIMAL_LIMITS) -> Decimal:
    """Sum decimals exactly (no silent rounding); the total must stay within `limits`."""
    context = _financial_context()
    total = Decimal(0)
    try:
        for item in values:
            total = context.add(total, item)
    except ArithmeticError as exc:
        raise DecimalBoundsError("Decimal summation cannot be represented exactly.") from exc
    return validate_decimal_bounds(total, limits)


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
