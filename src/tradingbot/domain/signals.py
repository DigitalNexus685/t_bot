"""Strategy signal proposal contract (strictly separated from order execution)."""

from typing import Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.domain.enums import EntryType, Regime, SignalSide, Timeframe
from tradingbot.domain.primitives import (
    ExactDecimal,
    FrozenDecimalMap,
    NonEmptyStr,
    PositiveDecimal,
    Symbol,
    UtcDatetime,
    empty_decimal_map,
    new_domain_id,
)

_PRICE_REQUIRED_ENTRY_TYPES: frozenset[EntryType] = frozenset({EntryType.LIMIT, EntryType.STOP})


class Signal(BaseModel):
    """Immutable strategy proposal describing directional intent, stop, rationale, and context.

    A `Signal` is a hypothesis-driven proposal, never an executable order. It must pass
    signal arbitration and standalone risk evaluation before an `OrderIntent` can be approved.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    signal_id: NonEmptyStr = Field(default_factory=new_domain_id)
    strategy_id: NonEmptyStr
    strategy_version: NonEmptyStr = "0.1.0"
    symbol: Symbol
    timeframe: Timeframe
    timestamp: UtcDatetime
    side: SignalSide
    entry_type: EntryType
    proposed_entry: PositiveDecimal | None = None
    proposed_stop: PositiveDecimal | None = None
    proposed_target: PositiveDecimal | None = None
    score: ExactDecimal | None = None
    rationale: NonEmptyStr
    features: FrozenDecimalMap = Field(default_factory=empty_decimal_map)
    regime: Regime
    expires_at: UtcDatetime | None = None
    source_candle_close_time: UtcDatetime | None = None

    @model_validator(mode="after")
    def _validate_signal_invariants(self) -> Self:
        if self.expires_at is not None and self.expires_at <= self.timestamp:
            raise ValueError(
                f"Signal expires_at ({self.expires_at.isoformat()}) must be strictly after "
                f"timestamp ({self.timestamp.isoformat()})."
            )
        if (
            self.source_candle_close_time is not None
            and self.source_candle_close_time > self.timestamp
        ):
            raise ValueError(
                "Look-ahead violation: Signal timestamp cannot precede source_candle_close_time."
            )

        match self.side:
            case SignalSide.LONG:
                if self.entry_type is EntryType.NONE:
                    raise ValueError("LONG signal cannot use entry_type=NONE.")
                if self.proposed_stop is None:
                    raise ValueError("LONG signal requires an explicit proposed_stop price.")
                if self.entry_type in _PRICE_REQUIRED_ENTRY_TYPES and self.proposed_entry is None:
                    raise ValueError(
                        f"LONG signal with entry_type={self.entry_type.value} "
                        "requires proposed_entry."
                    )
                if self.proposed_entry is not None:
                    if self.proposed_stop >= self.proposed_entry:
                        raise ValueError(
                            f"LONG proposed_stop ({self.proposed_stop}) must be strictly below "
                            f"proposed_entry ({self.proposed_entry})."
                        )
                    if (
                        self.proposed_target is not None
                        and self.proposed_target <= self.proposed_entry
                    ):
                        raise ValueError(
                            f"LONG proposed_target ({self.proposed_target}) must be strictly "
                            f"above proposed_entry ({self.proposed_entry})."
                        )
            case SignalSide.SHORT:
                if self.entry_type is EntryType.NONE:
                    raise ValueError("SHORT signal cannot use entry_type=NONE.")
                if self.proposed_stop is None:
                    raise ValueError("SHORT signal requires an explicit proposed_stop price.")
                if self.entry_type in _PRICE_REQUIRED_ENTRY_TYPES and self.proposed_entry is None:
                    raise ValueError(
                        f"SHORT signal with entry_type={self.entry_type.value} "
                        "requires proposed_entry."
                    )
                if self.proposed_entry is not None:
                    if self.proposed_stop <= self.proposed_entry:
                        raise ValueError(
                            f"SHORT proposed_stop ({self.proposed_stop}) must be strictly above "
                            f"proposed_entry ({self.proposed_entry})."
                        )
                    if (
                        self.proposed_target is not None
                        and self.proposed_target >= self.proposed_entry
                    ):
                        raise ValueError(
                            f"SHORT proposed_target ({self.proposed_target}) must be strictly "
                            f"below proposed_entry ({self.proposed_entry})."
                        )
            case SignalSide.FLAT:
                if self.entry_type is not EntryType.NONE:
                    raise ValueError("FLAT signal must use entry_type=NONE.")
                if (
                    self.proposed_entry is not None
                    or self.proposed_stop is not None
                    or self.proposed_target is not None
                ):
                    raise ValueError(
                        "FLAT signal must not specify proposed_entry, proposed_stop, "
                        "or proposed_target."
                    )
            case _ as unreachable:
                assert_never(unreachable)

        return self
