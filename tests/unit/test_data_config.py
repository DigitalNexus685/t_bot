"""Stage 2 dataset configuration tests."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from tradingbot.data import (
    CloseTimeSemantics,
    CsvSchema,
    DatasetConfigError,
    HistoricalDatasetConfig,
    IncompleteCandlePolicy,
    load_dataset_configs,
)
from tradingbot.domain import DataSourceType, Timeframe
from unit.data_support import make_config

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_config_defaults_are_safe(tmp_path: Path) -> None:
    config = make_config(tmp_path / "x.csv")
    assert config.strict is True
    assert config.gaps_are_fatal is False
    assert config.incomplete_candle_policy is IncompleteCandlePolicy.REJECT
    assert config.close_time_semantics is CloseTimeSemantics.EXCLUSIVE
    assert config.exchange == "unknown"
    assert config.max_reported_issues == 1000
    assert config.csv_schema == CsvSchema()


def test_config_is_frozen_and_rejects_unknown_keys(tmp_path: Path) -> None:
    config = make_config(tmp_path / "x.csv")
    with pytest.raises(ValidationError):
        config.strict = False  # type: ignore[misc]
    with pytest.raises(ValidationError):
        make_config(tmp_path / "x.csv", api_key="not-allowed")


def test_source_type_is_required_and_exchange_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        HistoricalDatasetConfig.model_validate(
            {"path": tmp_path / "x.csv", "symbol": "BTC/USDT", "timeframe": "5m"}
        )
    with pytest.raises(ValidationError, match="not EXCHANGE"):
        make_config(tmp_path / "x.csv", source_type=DataSourceType.EXCHANGE)
    config = make_config(tmp_path / "x.csv", source_type=DataSourceType.HISTORICAL_FILE)
    assert config.source_type is DataSourceType.HISTORICAL_FILE


def test_path_must_be_csv(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match=r"\.csv"):
        make_config(tmp_path / "data.txt")


@pytest.mark.parametrize("limit", [0, 100_001])
def test_max_reported_issues_bounds(tmp_path: Path, limit: int) -> None:
    with pytest.raises(ValidationError):
        make_config(tmp_path / "x.csv", max_reported_issues=limit)


def test_symbol_and_timeframe_are_normalized(tmp_path: Path) -> None:
    config = make_config(tmp_path / "x.csv", symbol=" eth/usdt ", timeframe="1h")
    assert config.symbol == "ETH/USDT"
    assert config.timeframe is Timeframe.H1


def test_schema_rejects_duplicate_and_empty_names() -> None:
    with pytest.raises(ValidationError, match="unique"):
        CsvSchema(open="price", close="price")
    with pytest.raises(ValidationError, match="empty"):
        CsvSchema(volume="   ")


def test_schema_optional_columns_can_be_disabled() -> None:
    schema = CsvSchema(symbol=None, timeframe=None, open_time=" ts ")
    assert schema.optional_columns() == {}
    assert schema.required_columns()["open_time"] == "ts"
    assert set(CsvSchema().optional_columns()) == {"symbol", "timeframe"}


def test_example_config_file_loads() -> None:
    configs = load_dataset_configs(REPO_ROOT / "config" / "datasets.example.yaml")
    assert len(configs) == 1
    config = configs[0]
    assert config.symbol == "BTC/USDT"
    assert config.timeframe is Timeframe.M5
    assert config.source_type is DataSourceType.HISTORICAL_FILE
    assert config.path == REPO_ROOT / "config" / ".." / "data" / "raw" / "btcusdt_5m.csv"
    assert config.strict is True


def test_load_configs_resolves_relative_and_keeps_absolute_paths(tmp_path: Path) -> None:
    absolute = (tmp_path / "abs.csv").as_posix()
    yaml_file = tmp_path / "datasets.yaml"
    yaml_file.write_text(
        "datasets:\n"
        "  - {path: rel.csv, symbol: BTC/USDT, timeframe: 5m, source_type: SYNTHETIC}\n"
        f"  - {{path: '{absolute}', symbol: ETH/USDT, timeframe: 1h, source_type: SYNTHETIC}}\n",
        encoding="utf-8",
    )
    first, second = load_dataset_configs(yaml_file)
    assert first.path == tmp_path / "rel.csv"
    assert second.path == Path(absolute)
    assert second.timeframe is Timeframe.H1


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("datasets: []\n", "non-empty list"),
        ("datasets: nope\n", "non-empty list"),
        ("other: 1\n", "top-level 'datasets'"),
        ("- a\n- b\n", "top-level 'datasets'"),
        ("datasets:\n  - just-a-string\n", "must be a mapping"),
        ("datasets: [unclosed\n", "Failed to read"),
        (
            "datasets:\n  - {path: a.csv, symbol: BTC/USDT, timeframe: 5m,"
            " source_type: SYNTHETIC, api_secret: hunter2}\n",
            "api_secret",
        ),
        (
            "datasets:\n"
            "  - {path: a.csv, symbol: BTC/USDT, timeframe: 7m, source_type: SYNTHETIC}\n",
            "timeframe",
        ),
    ],
)
def test_load_configs_rejects_invalid_files(tmp_path: Path, content: str, message: str) -> None:
    yaml_file = tmp_path / "bad.yaml"
    yaml_file.write_text(content, encoding="utf-8")
    with pytest.raises(DatasetConfigError, match=message) as excinfo:
        load_dataset_configs(yaml_file)
    assert "hunter2" not in str(excinfo.value)


def test_load_configs_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DatasetConfigError, match="Failed to read"):
        load_dataset_configs(tmp_path / "missing.yaml")
