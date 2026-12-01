"""Hierarchical YAML + environment configuration loader with secret guards."""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import yaml
from dotenv import dotenv_values
from pydantic import ValidationError

from tradingbot.config.models import AppConfig, CredentialsConfig

ENV_NESTED_PREFIX: Final[str] = "TRADINGBOT__"
ENV_NESTED_DELIMITER: Final[str] = "__"

_FORBIDDEN_YAML_SECRET_KEYS: Final[frozenset[str]] = frozenset(
    {
        "credentials",
        "api_key",
        "apikey",
        "api_secret",
        "apisecret",
        "api_passphrase",
        "api_token",
        "passphrase",
        "private_key",
        "secret",
        "secret_key",
        "access_token",
        "refresh_token",
        "auth_token",
        "token",
        "password",
        "passwd",
        "mnemonic",
    }
)


class ConfigurationError(ValueError):
    """Raised when configuration files or overrides fail safety or schema validation."""


def _default_config_path() -> Path | None:
    """Locate repository `config/default.yaml` relative to current working directory or package."""
    cwd_candidate = Path.cwd() / "config" / "default.yaml"
    if cwd_candidate.is_file():
        return cwd_candidate
    repo_candidate = Path(__file__).resolve().parents[3] / "config" / "default.yaml"
    if repo_candidate.is_file():
        return repo_candidate
    return None


def _reject_yaml_secrets(node: object, path: str = "") -> None:
    """Fail immediately if a YAML file contains secret or credential keys."""
    if isinstance(node, Mapping):
        for raw_key, child in node.items():
            key_str = str(raw_key)
            normalized = key_str.strip().lower()
            dotted = f"{path}.{key_str}" if path else key_str
            if normalized in _FORBIDDEN_YAML_SECRET_KEYS:
                raise ConfigurationError(
                    f"Forbidden secret key {dotted!r} found in YAML configuration. "
                    "Secrets must only be supplied via environment variables."
                )
            _reject_yaml_secrets(child, dotted)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _reject_yaml_secrets(item, f"{path}[{index}]")


def _load_yaml_mapping(file_path: Path) -> dict[str, Any]:
    """Safely parse a YAML file into a string-keyed dictionary."""
    if not file_path.is_file():
        raise ConfigurationError(f"Configuration file does not exist: {file_path}")
    try:
        raw_text = file_path.read_text(encoding="utf-8")
        parsed: object = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Failed to read YAML configuration {file_path}: {exc}") from exc

    if parsed is None:
        return {}
    if not isinstance(parsed, Mapping):
        raise ConfigurationError(
            f"Top-level YAML content in {file_path} must be a mapping, got {type(parsed).__name__}."
        )

    _reject_yaml_secrets(parsed)
    return {str(k): v for k, v in parsed.items()}


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge `override` onto `base` without mutating inputs."""
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, Mapping):
            merged[key] = _deep_merge(existing, value)
        else:
            merged[key] = value
    return merged


def _parse_env_scalar(raw_value: str) -> object:
    """Parse scalar or JSON-like list values from environment variable strings."""
    stripped = raw_value.strip()
    lower = stripped.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if stripped.startswith("[") and stripped.endswith("]"):
        try:
            loaded: object = yaml.safe_load(stripped)
        except yaml.YAMLError:
            return stripped
        return loaded
    return stripped


def _extract_env_overrides(environ: Mapping[str, str]) -> dict[str, Any]:
    """Collect nested `TRADINGBOT__SECTION__KEY` overrides from an environment mapping."""
    overrides: dict[str, Any] = {}
    for env_key, env_val in environ.items():
        if not env_key.startswith(ENV_NESTED_PREFIX):
            continue
        raw_segments = env_key[len(ENV_NESTED_PREFIX) :].split(ENV_NESTED_DELIMITER)
        segments = [seg.strip().lower() for seg in raw_segments if seg.strip()]
        if not segments:
            continue
        if any(seg in _FORBIDDEN_YAML_SECRET_KEYS for seg in segments):
            raise ConfigurationError(
                f"Credential environment variable {env_key!r} must use single-underscore "
                "TRADINGBOT_API_KEY / TRADINGBOT_API_SECRET / TRADINGBOT_API_PASSPHRASE, "
                "not nested config overrides."
            )
        cursor: dict[str, Any] = overrides
        for segment in segments[:-1]:
            next_node = cursor.get(segment)
            if not isinstance(next_node, dict):
                next_node = {}
                cursor[segment] = next_node
            cursor = next_node
        cursor[segments[-1]] = _parse_env_scalar(env_val)
    return overrides


def _build_effective_environ(
    environ: Mapping[str, str] | None,
    env_file: Path | None,
) -> dict[str, str]:
    """Combine optional `.env` file entries with explicit or process environment variables."""
    combined: dict[str, str] = {}
    if env_file is not None:
        if not env_file.is_file():
            raise ConfigurationError(f"Environment file does not exist: {env_file}")
        for key, value in dotenv_values(env_file).items():
            if value is not None:
                combined[key] = value
    source_env: Mapping[str, str] = os.environ if environ is None else environ
    combined.update(source_env)
    return combined


def _load_credentials(environ: Mapping[str, str]) -> CredentialsConfig:
    """Load optional credentials exclusively from environment variables."""
    return CredentialsConfig.model_validate(
        {
            "api_key": environ.get("TRADINGBOT_API_KEY"),
            "api_secret": environ.get("TRADINGBOT_API_SECRET"),
            "api_passphrase": environ.get("TRADINGBOT_API_PASSPHRASE"),
        }
    )


def load_config(
    config_path: Path | str | None = None,
    *,
    base_config_path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
    env_file: Path | str | None = None,
    use_default_base: bool = True,
) -> AppConfig:
    """Load, merge, and strictly validate `AppConfig`.

    Precedence (lowest to highest):
    1. Built-in `AppConfig` model defaults
    2. `base_config_path` (or `config/default.yaml` when `use_default_base=True`)
    3. `config_path` overlay YAML (if provided)
    4. Optional `env_file` (`.env`) values
    5. Explicit `environ` / process environment variables (`TRADINGBOT__*`)
    """
    resolved_env_file = Path(env_file) if env_file is not None else None
    env_map = _build_effective_environ(environ, resolved_env_file)
    merged_data: dict[str, Any] = {}

    resolved_base: Path | None = None
    if base_config_path is not None:
        resolved_base = Path(base_config_path)
    elif use_default_base:
        resolved_base = _default_config_path()

    if resolved_base is not None:
        merged_data = _deep_merge(merged_data, _load_yaml_mapping(resolved_base))

    if config_path is not None:
        overlay_path = Path(config_path)
        if resolved_base is None or overlay_path.resolve() != resolved_base.resolve():
            merged_data = _deep_merge(merged_data, _load_yaml_mapping(overlay_path))

    env_overrides = _extract_env_overrides(env_map)
    if env_overrides:
        merged_data = _deep_merge(merged_data, env_overrides)

    try:
        credentials = _load_credentials(env_map)
        return AppConfig(**merged_data, credentials=credentials)
    except ValidationError as exc:
        sanitized_errors: list[str] = []
        for err in exc.errors(include_url=False, include_input=False):
            loc = ".".join(str(part) for part in err.get("loc", ()))
            msg = err.get("msg", "Invalid value")
            sanitized_errors.append(f"{loc}: {msg}" if loc else msg)
        summary = "; ".join(sanitized_errors)
        raise ConfigurationError(f"Configuration validation failed: {summary}") from None
