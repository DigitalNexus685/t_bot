"""Stage 0-4 bootstrap and architectural import-boundary verification tests."""

import ast
import sys
from pathlib import Path

import pytest

import tradingbot

_ALLOWED_SUBPACKAGES: frozenset[str] = frozenset(
    {"config", "data", "domain", "indicators", "logging", "regime"}
)
_ALLOWED_REGIME_EXTERNAL_IMPORTS: frozenset[str] = frozenset({"pydantic", "yaml"})
_ALLOWED_REGIME_INTERNAL_PACKAGES: frozenset[str] = frozenset(
    {"tradingbot.domain", "tradingbot.indicators", "tradingbot.regime"}
)
_ALLOWED_INDICATOR_EXTERNAL_IMPORTS: frozenset[str] = frozenset({"pydantic"})
_ALLOWED_INDICATOR_INTERNAL_PACKAGES: frozenset[str] = frozenset(
    {"tradingbot.domain", "tradingbot.indicators"}
)
_ALLOWED_DOMAIN_EXTERNAL_IMPORTS: frozenset[str] = frozenset({"pydantic"})
_ALLOWED_DATA_EXTERNAL_IMPORTS: frozenset[str] = frozenset({"pydantic", "yaml"})
_ALLOWED_DATA_INTERNAL_PACKAGES: frozenset[str] = frozenset(
    {"tradingbot.data", "tradingbot.domain", "tradingbot.logging"}
)
_FORBIDDEN_DATA_STDLIB_MODULES: frozenset[str] = frozenset(
    {
        "asyncio",
        "ftplib",
        "http",
        "multiprocessing",
        "smtplib",
        "socket",
        "sqlite3",
        "ssl",
        "subprocess",
        "urllib",
        "xmlrpc",
    }
)


def _package_root() -> Path:
    return Path(tradingbot.__file__).resolve().parent


def _imported_modules(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.append(node.module)
    return modules


def _is_within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def test_package_version_exposed() -> None:
    assert tradingbot.__version__ == "0.1.0"


def test_package_contains_only_stage0_to_stage4_modules() -> None:
    present_dirs = {
        child.name
        for child in _package_root().iterdir()
        if child.is_dir() and not child.name.startswith("__")
    }
    assert present_dirs == _ALLOWED_SUBPACKAGES


def test_domain_layer_has_zero_infrastructure_or_exchange_dependencies() -> None:
    stdlib_modules = sys.stdlib_module_names
    for py_file in sorted((_package_root() / "domain").glob("*.py")):
        for module in _imported_modules(py_file):
            top_pkg = module.split(".")[0]
            if top_pkg == "tradingbot":
                assert _is_within(module, "tradingbot.domain"), (
                    f"Domain layer {py_file.name} must not depend on {module!r} "
                    "(innermost-layer violation)."
                )
            else:
                assert top_pkg in stdlib_modules or top_pkg in _ALLOWED_DOMAIN_EXTERNAL_IMPORTS, (
                    f"Forbidden third-party/exchange import {module!r} in {py_file.name}"
                )


def test_data_layer_depends_only_on_domain_logging_and_safe_libraries() -> None:
    stdlib_modules = sys.stdlib_module_names
    data_files = sorted((_package_root() / "data").glob("*.py"))
    assert data_files
    for py_file in data_files:
        for module in _imported_modules(py_file):
            top_pkg = module.split(".")[0]
            if top_pkg == "tradingbot":
                assert any(_is_within(module, p) for p in _ALLOWED_DATA_INTERNAL_PACKAGES), (
                    f"Data layer {py_file.name} must not depend on {module!r}."
                )
            elif top_pkg in stdlib_modules:
                assert top_pkg not in _FORBIDDEN_DATA_STDLIB_MODULES, (
                    f"Data layer {py_file.name} must not import network/DB/process module "
                    f"{module!r} (no exchange connectivity in Stage 2)."
                )
            else:
                assert top_pkg in _ALLOWED_DATA_EXTERNAL_IMPORTS, (
                    f"Forbidden third-party import {module!r} in {py_file.name}"
                )


@pytest.mark.parametrize("package", ["domain", "config", "logging"])
def test_inner_layers_never_import_data_layer(package: str) -> None:
    for py_file in sorted((_package_root() / package).glob("*.py")):
        for module in _imported_modules(py_file):
            assert not _is_within(module, "tradingbot.data"), (
                f"{package}/{py_file.name} must not depend on the data layer ({module!r})."
            )


def test_indicator_layer_depends_only_on_domain_and_pydantic() -> None:
    stdlib_modules = sys.stdlib_module_names
    indicator_files = sorted((_package_root() / "indicators").glob("*.py"))
    assert indicator_files
    for py_file in indicator_files:
        for module in _imported_modules(py_file):
            top_pkg = module.split(".")[0]
            if top_pkg == "tradingbot":
                assert any(_is_within(module, p) for p in _ALLOWED_INDICATOR_INTERNAL_PACKAGES), (
                    f"Indicator layer {py_file.name} must not depend on {module!r} "
                    "(no data, config, exchange, strategy, risk, or execution coupling)."
                )
            elif top_pkg in stdlib_modules:
                assert top_pkg not in _FORBIDDEN_DATA_STDLIB_MODULES, (
                    f"Indicator layer {py_file.name} must not import network/DB/process module "
                    f"{module!r}."
                )
                assert top_pkg not in {"random", "math"}, (
                    f"Indicator layer {py_file.name} must stay Decimal-based and deterministic "
                    f"({module!r})."
                )
            else:
                assert top_pkg in _ALLOWED_INDICATOR_EXTERNAL_IMPORTS, (
                    f"Forbidden third-party import {module!r} in {py_file.name}"
                )


def test_regime_layer_depends_only_on_domain_indicators_and_safe_libraries() -> None:
    stdlib_modules = sys.stdlib_module_names
    regime_files = sorted((_package_root() / "regime").glob("*.py"))
    assert regime_files
    for py_file in regime_files:
        for module in _imported_modules(py_file):
            top_pkg = module.split(".")[0]
            if top_pkg == "tradingbot":
                assert any(_is_within(module, p) for p in _ALLOWED_REGIME_INTERNAL_PACKAGES), (
                    f"Regime layer {py_file.name} must not depend on {module!r} "
                    "(no data-store, config, exchange, strategy, risk, or execution coupling)."
                )
            elif top_pkg in stdlib_modules:
                assert top_pkg not in _FORBIDDEN_DATA_STDLIB_MODULES, (
                    f"Regime layer {py_file.name} must not import network/DB/process module "
                    f"{module!r}."
                )
                assert top_pkg not in {"random", "math"}, (
                    f"Regime layer {py_file.name} must stay Decimal-based and deterministic "
                    f"({module!r})."
                )
            else:
                assert top_pkg in _ALLOWED_REGIME_EXTERNAL_IMPORTS, (
                    f"Forbidden third-party import {module!r} in {py_file.name}"
                )


@pytest.mark.parametrize("package", ["indicators", "regime"])
def test_calculation_layers_never_use_binary_floats(package: str) -> None:
    for py_file in sorted((_package_root() / package).glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            assert not (isinstance(node, ast.Name) and node.id == "float"), (
                f"{py_file.name}:{node.lineno} must not use float."
            )
            assert not (isinstance(node, ast.Constant) and isinstance(node.value, float)), (
                f"{py_file.name}:{node.lineno} must not use float literals."
            )


@pytest.mark.parametrize("package", ["domain", "config", "logging", "data"])
def test_other_layers_never_import_indicators(package: str) -> None:
    for py_file in sorted((_package_root() / package).glob("*.py")):
        for module in _imported_modules(py_file):
            assert not _is_within(module, "tradingbot.indicators"), (
                f"{package}/{py_file.name} must not depend on the indicator layer ({module!r})."
            )


@pytest.mark.parametrize("package", ["domain", "config", "logging", "data", "indicators"])
def test_other_layers_never_import_regime(package: str) -> None:
    for py_file in sorted((_package_root() / package).glob("*.py")):
        for module in _imported_modules(py_file):
            assert not _is_within(module, "tradingbot.regime"), (
                f"{package}/{py_file.name} must not depend on the regime layer ({module!r})."
            )
