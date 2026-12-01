"""Stage 0-1 bootstrap and architectural import-boundary verification tests."""

import ast
import sys
from pathlib import Path

import tradingbot

_ALLOWED_STAGE1_SUBPACKAGES: frozenset[str] = frozenset({"config", "domain", "logging"})
_ALLOWED_DOMAIN_EXTERNAL_IMPORTS: frozenset[str] = frozenset({"pydantic"})


def test_package_version_exposed() -> None:
    assert tradingbot.__version__ == "0.1.0"


def test_package_contains_only_stage0_and_stage1_modules() -> None:
    package_root = Path(tradingbot.__file__).resolve().parent
    present_dirs = {
        child.name
        for child in package_root.iterdir()
        if child.is_dir() and not child.name.startswith("__")
    }
    assert present_dirs == _ALLOWED_STAGE1_SUBPACKAGES


def test_domain_layer_has_zero_infrastructure_or_exchange_dependencies() -> None:
    domain_dir = Path(tradingbot.__file__).resolve().parent / "domain"
    stdlib_modules = sys.stdlib_module_names

    for py_file in sorted(domain_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_pkg = alias.name.split(".")[0]
                    assert (
                        top_pkg in stdlib_modules
                        or top_pkg in _ALLOWED_DOMAIN_EXTERNAL_IMPORTS
                        or alias.name.startswith("tradingbot.domain")
                    ), f"Forbidden import {alias.name!r} in {py_file.name}"
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                top_pkg = node.module.split(".")[0]
                if top_pkg == "tradingbot":
                    assert node.module == "tradingbot.domain" or node.module.startswith(
                        "tradingbot.domain."
                    ), (
                        f"Domain layer {py_file.name} must not depend on "
                        f"{node.module!r} (innermost-layer violation)."
                    )
                else:
                    assert (
                        top_pkg in stdlib_modules or top_pkg in _ALLOWED_DOMAIN_EXTERNAL_IMPORTS
                    ), f"Forbidden third-party/exchange import {node.module!r} in {py_file.name}"
