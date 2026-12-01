"""Stage 2 HistoricalCandleStore tests: access, repository, and snapshot integrity."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from tradingbot.data import (
    CandleConflictError,
    DuplicateDatasetError,
    HistoricalCandleStore,
    IncompleteCandlePolicy,
    InsufficientHistoryError,
    ReadOnlySeriesError,
    UnknownDatasetError,
)
from tradingbot.domain import (
    Candle,
    CandleRepository,
    DataQualityStatus,
    IncompleteCandleError,
    MarketDataProvider,
    StaleMarketDataError,
    Timeframe,
)
from unit.data_support import BASE_OPEN, NAIVE_TIME, STEP, csv_line, load_lines, open_at


def make_store(
    tmp_path: Path, indices: list[int], *, name: str = "data.csv", **overrides: Any
) -> HistoricalCandleStore:
    store = HistoricalCandleStore()
    store.add_dataset(load_lines(tmp_path, [csv_line(i) for i in indices], name=name, **overrides))
    return store


def eth_candles(tmp_path: Path, count: int, *, start: int = 0) -> tuple[Candle, ...]:
    lines = [csv_line(i, symbol="ETH/USDT") for i in range(start, start + count)]
    return load_lines(tmp_path, lines, symbol="ETH/USDT", name="eth.csv").candles


# --------------------------------------------------------------------------- protocols / registry


def test_store_satisfies_stage1_protocols(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(3)))
    assert isinstance(store, MarketDataProvider)
    assert isinstance(store, CandleRepository)


def test_registry_is_deterministic_and_rejects_duplicates(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(3)))
    eth = load_lines(tmp_path, [csv_line(0, symbol="ETH/USDT")], symbol="ETH/USDT", name="eth.csv")
    store.add_dataset(eth)
    assert store.datasets() == (("BTC/USDT", Timeframe.M5), ("ETH/USDT", Timeframe.M5))
    with pytest.raises(DuplicateDatasetError):
        store.add_dataset(eth)
    report = store.get_report("btc/usdt", Timeframe.M5)
    assert report is not None
    assert report.valid_rows == 3


def test_unknown_dataset_raises(tmp_path: Path) -> None:
    store = make_store(tmp_path, [0])
    with pytest.raises(UnknownDatasetError):
        store.fetch_candles("SOL/USDT", Timeframe.M5, open_at(0), open_at(1))
    with pytest.raises(UnknownDatasetError):
        store.get_report("BTC/USDT", Timeframe.H1)


# --------------------------------------------------------------------------- fetch


def test_fetch_returns_contained_candles_in_order(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(10)))
    fetched = store.fetch_candles("BTC/USDT", Timeframe.M5, open_at(2), open_at(5))
    assert [candle.open_time for candle in fetched] == [open_at(2), open_at(3), open_at(4)]
    assert isinstance(fetched, tuple)


def test_fetch_excludes_candles_still_forming_at_end(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(10)))
    end = open_at(5) + timedelta(minutes=1)
    fetched = store.fetch_candles("BTC/USDT", Timeframe.M5, open_at(0), end)
    assert fetched[-1].open_time == open_at(4)
    assert len(fetched) == 5


def test_fetch_includes_candle_ending_exactly_at_end_and_skips_before_start(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path, list(range(10)))
    start = open_at(3) + timedelta(seconds=1)
    fetched = store.fetch_candles("BTC/USDT", Timeframe.M5, start, open_at(6))
    assert [candle.open_time for candle in fetched] == [open_at(4), open_at(5)]


def test_fetch_accepts_non_utc_offsets_and_symbol_case(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(4)))
    zone = timezone(timedelta(hours=2))
    fetched = store.get_candles("btc/usdt", Timeframe.M5, open_at(0).astimezone(zone), open_at(2))
    assert len(fetched) == 2


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (NAIVE_TIME, BASE_OPEN + STEP),
        (BASE_OPEN, NAIVE_TIME),
        (BASE_OPEN + STEP, BASE_OPEN),
        (BASE_OPEN, BASE_OPEN),
    ],
    ids=["naive_start", "naive_end", "reversed", "empty_range"],
)
def test_fetch_rejects_bad_ranges(tmp_path: Path, start: datetime, end: datetime) -> None:
    store = make_store(tmp_path, [0, 1])
    with pytest.raises(ValueError, match=r"timezone-aware|end must be after start"):
        store.fetch_candles("BTC/USDT", Timeframe.M5, start, end)


def test_fetch_is_non_mutating_and_repeatable(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(5)))
    first = store.fetch_candles("BTC/USDT", Timeframe.M5, open_at(0), open_at(5))
    second = store.fetch_candles("BTC/USDT", Timeframe.M5, open_at(0), open_at(5))
    assert first == second
    assert first is not second
    assert first[0] is second[0]


def test_fetch_hides_incomplete_tail_unless_requested(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(1, is_closed="false")]
    store = HistoricalCandleStore()
    store.add_dataset(
        load_lines(tmp_path, lines, incomplete_candle_policy=IncompleteCandlePolicy.KEEP_AS_TAIL)
    )
    default = store.fetch_candles("BTC/USDT", Timeframe.M5, open_at(0), open_at(2))
    with_tail = store.fetch_candles(
        "BTC/USDT", Timeframe.M5, open_at(0), open_at(2), include_incomplete=True
    )
    assert len(default) == 1
    assert len(with_tail) == 2


# --------------------------------------------------------------------------- repository


def test_save_candles_is_idempotent_and_ordered(tmp_path: Path) -> None:
    candles = eth_candles(tmp_path, 4)
    store = HistoricalCandleStore()
    assert store.save_candles([candles[2], candles[0], candles[1]]) == 3
    assert store.save_candles(list(candles)) == 1
    assert store.save_candles(list(candles)) == 0
    fetched = store.get_candles("ETH/USDT", Timeframe.M5, open_at(0), open_at(4))
    assert [candle.open_time for candle in fetched] == [open_at(i) for i in range(4)]
    assert store.get_report("ETH/USDT", Timeframe.M5) is None


def test_save_candles_rejects_conflicting_candle(tmp_path: Path) -> None:
    candles = eth_candles(tmp_path, 2)
    store = HistoricalCandleStore()
    store.save_candles(candles)
    changed = candles[0].model_copy(update={"volume": candles[0].volume + 1})
    with pytest.raises(CandleConflictError, match="Conflicting"):
        store.save_candles([changed])


def test_save_candles_rejects_misaligned_candle(tmp_path: Path) -> None:
    candles = eth_candles(tmp_path, 2)
    store = HistoricalCandleStore()
    store.save_candles(candles[:1])
    shift = timedelta(minutes=2)
    shifted = candles[1].model_copy(
        update={
            "open_time": candles[1].open_time + shift,
            "close_time": candles[1].close_time + shift,
        }
    )
    with pytest.raises(CandleConflictError, match="aligned"):
        store.save_candles([shifted])


def test_save_candles_batch_is_atomic(tmp_path: Path) -> None:
    candles = eth_candles(tmp_path, 3)
    store = HistoricalCandleStore()
    store.save_candles(candles[:1])
    conflicting = candles[0].model_copy(update={"volume": candles[0].volume + 1})
    with pytest.raises(CandleConflictError):
        store.save_candles([candles[1], candles[2], conflicting])
    fetched = store.get_candles("ETH/USDT", Timeframe.M5, open_at(0), open_at(3))
    assert len(fetched) == 1


def test_loaded_datasets_are_read_only(tmp_path: Path) -> None:
    store = make_store(tmp_path, [0, 1])
    extra = load_lines(tmp_path, [csv_line(5)], name="extra.csv").candles
    with pytest.raises(ReadOnlySeriesError):
        store.save_candles(extra)


# --------------------------------------------------------------------------- snapshots


def test_snapshot_is_decision_ready_for_clean_fresh_data(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(10)))
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(10), 5)
    assert snapshot.quality is DataQualityStatus.OK
    assert [candle.open_time for candle in snapshot.candles] == [open_at(i) for i in range(5, 10)]
    assert snapshot.freshness.latest_bar_time == open_at(10)
    assert snapshot.freshness.age_seconds == 0
    assert snapshot.freshness.max_allowed_staleness_seconds == 300
    assert snapshot.timestamp == open_at(10)
    assert snapshot.require_decision_ready() is snapshot


def test_snapshot_never_leaks_future_candles(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(10)))
    as_of = open_at(6) + timedelta(minutes=1)
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 100)
    assert snapshot.candles[-1].open_time == open_at(5)
    assert all(candle.close_time <= as_of for candle in snapshot.candles)
    assert snapshot.freshness.age_seconds == 60
    assert snapshot.quality is DataQualityStatus.DEGRADED  # fewer than lookback available


def test_snapshot_without_history_raises(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(3)))
    with pytest.raises(InsufficientHistoryError):
        store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(1) - timedelta(seconds=1), 3)


def test_short_history_is_degraded_and_not_decision_ready(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(3)))
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(3), 10)
    assert snapshot.quality is DataQualityStatus.DEGRADED
    with pytest.raises(StaleMarketDataError, match="DEGRADED"):
        snapshot.require_decision_ready()


def test_gap_in_window_is_detected_and_blocks_decisions(tmp_path: Path) -> None:
    store = make_store(tmp_path, [0, 1, 2, 3, 6, 7, 8, 9])
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(10), 8)
    assert snapshot.quality is DataQualityStatus.GAP_DETECTED
    with pytest.raises(StaleMarketDataError, match="GAP_DETECTED"):
        snapshot.require_decision_ready()


def test_gap_outside_window_does_not_degrade_snapshot(tmp_path: Path) -> None:
    store = make_store(tmp_path, [0, 1, 4, 5, 6, 7, 8, 9])
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(10), 4)
    assert snapshot.quality is DataQualityStatus.OK


def test_stale_snapshot_is_flagged_and_blocks_decisions(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(10)))
    snapshot = store.create_snapshot(
        "BTC/USDT", Timeframe.M5, open_at(10) + timedelta(minutes=6), 5
    )
    assert snapshot.freshness.is_stale
    assert snapshot.quality is DataQualityStatus.STALE
    with pytest.raises(StaleMarketDataError, match="stale"):
        snapshot.require_decision_ready()


def test_custom_staleness_allowance_is_respected(tmp_path: Path) -> None:
    store = make_store(tmp_path, list(range(10)))
    as_of = open_at(10) + timedelta(minutes=6)
    relaxed = store.create_snapshot(
        "BTC/USDT", Timeframe.M5, as_of, 5, max_staleness=timedelta(minutes=10)
    )
    assert relaxed.quality is DataQualityStatus.OK
    assert relaxed.freshness.max_allowed_staleness_seconds == 600


def test_incomplete_tail_is_excluded_by_default_and_flagged_when_included(
    tmp_path: Path,
) -> None:
    store = HistoricalCandleStore()
    store.add_dataset(
        load_lines(
            tmp_path,
            [csv_line(0), csv_line(1), csv_line(2, is_closed="false")],
            incomplete_candle_policy=IncompleteCandlePolicy.KEEP_AS_TAIL,
        )
    )
    as_of = open_at(2) + timedelta(minutes=1)
    plain = store.create_snapshot("BTC/USDT", Timeframe.M5, as_of, 5)
    assert all(candle.is_closed for candle in plain.candles)
    with_tail = store.create_snapshot(
        "BTC/USDT", Timeframe.M5, as_of, 5, include_incomplete_tail=True
    )
    assert with_tail.candles[-1].is_closed is False
    assert with_tail.quality is DataQualityStatus.INCOMPLETE
    with pytest.raises(IncompleteCandleError):
        with_tail.require_decision_ready()


def test_future_incomplete_tail_is_never_included(tmp_path: Path) -> None:
    store = HistoricalCandleStore()
    store.add_dataset(
        load_lines(
            tmp_path,
            [csv_line(0), csv_line(1), csv_line(5, is_closed="false")],
            incomplete_candle_policy=IncompleteCandlePolicy.KEEP_AS_TAIL,
        )
    )
    snapshot = store.create_snapshot(
        "BTC/USDT", Timeframe.M5, open_at(2), 5, include_incomplete_tail=True
    )
    assert all(candle.is_closed for candle in snapshot.candles)


def test_invalid_diagnostic_series_never_yields_ok_snapshot(tmp_path: Path) -> None:
    lines = [csv_line(0), csv_line(1), csv_line(2, close="bad"), csv_line(3)]
    store = HistoricalCandleStore()
    store.add_dataset(load_lines(tmp_path, lines, strict=False))
    snapshot = store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(4), 2)
    assert snapshot.quality is DataQualityStatus.INVALID
    with pytest.raises(StaleMarketDataError, match="INVALID"):
        snapshot.require_decision_ready()


def test_repository_built_series_supports_snapshots(tmp_path: Path) -> None:
    store = HistoricalCandleStore()
    store.save_candles(eth_candles(tmp_path, 6))
    snapshot = store.create_snapshot("ETH/USDT", Timeframe.M5, open_at(6), 6)
    assert snapshot.require_decision_ready().symbol == "ETH/USDT"


@pytest.mark.parametrize("lookback", [0, -1])
def test_snapshot_rejects_invalid_lookback(tmp_path: Path, lookback: int) -> None:
    store = make_store(tmp_path, [0, 1])
    with pytest.raises(ValueError, match="lookback"):
        store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(2), lookback)


def test_snapshot_rejects_bad_staleness_and_naive_time(tmp_path: Path) -> None:
    store = make_store(tmp_path, [0, 1])
    with pytest.raises(ValueError, match="max_staleness"):
        store.create_snapshot("BTC/USDT", Timeframe.M5, open_at(2), 1, max_staleness=timedelta(0))
    with pytest.raises(ValueError, match="timezone-aware"):
        store.create_snapshot("BTC/USDT", Timeframe.M5, NAIVE_TIME, 1)
