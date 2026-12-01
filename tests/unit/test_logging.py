"""Unit tests for UTC structured JSON logging and defense-in-depth secret redaction."""

import io
import json
from datetime import datetime

from pydantic import SecretStr

from tradingbot.config import load_config
from tradingbot.logging import (
    REDACTED_PLACEHOLDER,
    ROOT_PACKAGE_LOGGER_NAME,
    SecretRedactor,
    configure_logging,
    get_logger,
)


def test_structured_json_log_has_utc_timestamp_and_provenance() -> None:
    cfg = load_config(use_default_base=False)
    buffer = io.StringIO()
    configure_logging(cfg, stream=buffer)

    assert get_logger().name == ROOT_PACKAGE_LOGGER_NAME
    assert get_logger("tradingbot.already.prefixed").name == "tradingbot.already.prefixed"

    log = get_logger("data.loader")
    log.info(
        "Loaded historical candles",
        stack_info=True,
        extra={"symbol": "BTC/USDT", "count": 120},
    )

    raw_line = buffer.getvalue().strip()
    record = json.loads(raw_line)

    assert record["level"] == "INFO"
    assert record["service"] == "tradingbot"
    assert record["mode"] == "paper"
    assert record["config_hash"] == cfg.config_hash
    assert record["logger"] == "tradingbot.data.loader"
    assert record["message"] == "Loaded historical candles"
    assert record["context"] == {"symbol": "BTC/USDT", "count": 120}
    assert "stack_info" in record

    ts_str: str = record["timestamp"]
    assert ts_str.endswith("Z")
    parsed_ts = datetime.fromisoformat(ts_str)
    offset = parsed_ts.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 0


def test_sensitive_keys_collections_and_registered_secrets_are_redacted() -> None:
    raw_api_key = "key_live_never_show_991122"
    raw_api_secret = "sec_ultra_confidential_88776655"
    cfg = load_config(
        environ={
            "TRADINGBOT_API_KEY": raw_api_key,
            "TRADINGBOT_API_SECRET": raw_api_secret,
        },
        use_default_base=False,
    )

    buffer = io.StringIO()
    configure_logging(cfg, stream=buffer)
    log = get_logger("security_check")

    log.warning(
        "Auth failed for %s with header Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig "
        "and query api_secret=inline_leak_42 url https://botuser:botpass@exchange.example/api",
        raw_api_key,
        extra={
            "api_key": raw_api_key,
            "nested": {
                "authorization": "Bearer secret-jwt-token",
                "client_secret": "top-secret",
                "wrapped_secret": SecretStr("pydantic-secret"),
                "embedded_text": f"echoing {raw_api_secret} inside safe field",
                "tuple_items": (f"tuple_{raw_api_key}", "ok"),
                "list_items": [f"list_{raw_api_secret}"],
                "set_items": {f"set_{raw_api_key}"},
                "safe_metric": 42,
            },
        },
    )

    output = buffer.getvalue().strip()
    assert raw_api_key not in output
    assert raw_api_secret not in output
    assert "eyJhbGciOiJIUzI1NiJ9" not in output
    assert "inline_leak_42" not in output
    assert "botuser:botpass" not in output
    assert "secret-jwt-token" not in output
    assert "top-secret" not in output
    assert "pydantic-secret" not in output

    parsed = json.loads(output)
    assert parsed["context"]["api_key"] == REDACTED_PLACEHOLDER
    nested = parsed["context"]["nested"]
    assert nested["authorization"] == REDACTED_PLACEHOLDER
    assert nested["client_secret"] == REDACTED_PLACEHOLDER
    assert nested["wrapped_secret"] == REDACTED_PLACEHOLDER
    assert nested["embedded_text"] == f"echoing {REDACTED_PLACEHOLDER} inside safe field"
    assert nested["tuple_items"] == [f"tuple_{REDACTED_PLACEHOLDER}", "ok"]
    assert nested["list_items"] == [f"list_{REDACTED_PLACEHOLDER}"]
    assert nested["set_items"] == [f"set_{REDACTED_PLACEHOLDER}"]
    assert nested["safe_metric"] == 42


def test_secret_redactor_handles_empty_text() -> None:
    redactor = SecretRedactor(["abcd1234"])
    assert redactor.scrub_text("") == ""


def test_exception_tracebacks_scrub_secrets() -> None:
    secret_val = "passphrase_do_not_leak_7777"
    cfg = load_config(
        environ={"TRADINGBOT_API_PASSPHRASE": secret_val},
        use_default_base=False,
    )
    buffer = io.StringIO()
    configure_logging(cfg, stream=buffer)
    log = get_logger("errors")

    try:
        raise RuntimeError(f"Signing failed using {secret_val} and password=my_db_pass")
    except RuntimeError:
        log.exception("Unhandled error during request signing")

    output = buffer.getvalue().strip()
    assert secret_val not in output
    assert "my_db_pass" not in output

    parsed = json.loads(output)
    assert REDACTED_PLACEHOLDER in parsed["exception"]
    assert "RuntimeError" in parsed["exception"]


def test_human_readable_formatter_preserves_utc_and_redaction() -> None:
    secret_val = "secret_human_mode_554433"
    cfg = load_config(
        environ={
            "TRADINGBOT__LOGGING__JSON_OUTPUT": "false",
            "TRADINGBOT_API_SECRET": secret_val,
        },
        use_default_base=False,
    )
    buffer = io.StringIO()
    configure_logging(cfg, stream=buffer)
    log = get_logger("console")

    try:
        raise ValueError(f"Human exception leak {secret_val}")
    except ValueError:
        log.exception("Human log check %s", secret_val, extra={"api_token": "tok_12345"})

    line = buffer.getvalue().strip()
    assert secret_val not in line
    assert "tok_12345" not in line
    assert REDACTED_PLACEHOLDER in line
    assert "[ERROR] tradingbot[mode=paper" in line
    assert "Z [ERROR]" in line


def test_configure_logging_is_idempotent() -> None:
    cfg = load_config(use_default_base=False)
    buf1 = io.StringIO()
    buf2 = io.StringIO()

    configure_logging(cfg, stream=buf1)
    logger = configure_logging(cfg, stream=buf2)
    assert len(logger.handlers) == 1

    get_logger("idempotency").info("single emission")
    assert buf1.getvalue() == ""
    assert len(buf2.getvalue().strip().splitlines()) == 1
