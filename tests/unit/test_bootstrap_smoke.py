"""Stage 0 bootstrap and architectural boundary verification tests."""

from pathlib import Path

import tradingbot


def test_package_version_exposed() -> None:
    assert tradingbot.__version__ == "0.1.0"


def test_stage0_contains_no_premature_trading_or_execution_modules() -> None:
    package_root = Path(tradingbot.__file__).resolve().parent
    present_dirs = {
        child.name
        for child in package_root.iterdir()
        if child.is_dir() and not child.name.startswith("__")
    }
    assert present_dirs == {"config", "logging"}
