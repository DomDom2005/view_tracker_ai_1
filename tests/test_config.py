"""Testy konfiguracji: walidacja env, ścieżki per środowisko, redakcja logów."""

from __future__ import annotations

import io
import logging
import os
import sys
from pathlib import Path

import pytest

from view_tracker_ai_1 import __version__
from view_tracker_ai_1 import config as config_module
from view_tracker_ai_1.config import (
    API_BASE_URLS,
    AUTH_BASE_URLS,
    DEFAULT_USER_AGENT,
    Config,
    RedactionFilter,
    default_db_path,
    redact,
    setup_logging,
)
from view_tracker_ai_1.errors import ConfigError


def build(**env: str) -> Config:
    return Config.from_env(env, load_env_file=False)


# --- wartości domyślne ------------------------------------------------------
def test_defaults_from_empty_environment() -> None:
    config = build()
    assert config.env == "sandbox"
    assert config.client_id is None
    assert config.client_secret is None
    assert config.user_agent == DEFAULT_USER_AGENT
    assert config.user_agent.startswith(f"view_tracker_ai_1/{__version__}")
    assert config.allow_prod_writes is False
    assert config.log_level == "INFO"
    assert config.effective_db_path == default_db_path("sandbox")


def test_sandbox_and_prod_hosts() -> None:
    sandbox = build()
    prod = build(ALLEGRO_ENV="prod")
    assert sandbox.api_base_url == API_BASE_URLS["sandbox"]
    assert sandbox.auth_base_url == AUTH_BASE_URLS["sandbox"]
    assert prod.api_base_url == "https://api.allegro.pl"
    assert prod.auth_base_url == "https://allegro.pl/auth/oauth"
    assert prod.is_prod and not sandbox.is_prod


def test_env_is_case_insensitive_and_trimmed() -> None:
    assert build(ALLEGRO_ENV="  PROD ").env == "prod"


def test_overrides_change_env_and_db() -> None:
    config = build().with_overrides(env="prod", db_path=Path("data/x.db"))
    assert config.env == "prod"
    assert config.effective_db_path == Path("data/x.db")


def test_explicit_paths_are_used() -> None:
    config = build(TOKEN_STORE_PATH="tokens.json", DB_PATH="data/custom.db")
    assert config.token_store_path == Path("tokens.json")
    assert config.db_path == Path("data/custom.db")


# --- walidacja --------------------------------------------------------------
def test_invalid_env_is_rejected() -> None:
    with pytest.raises(ConfigError, match="ALLEGRO_ENV"):
        build(ALLEGRO_ENV="staging")


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        build(LOG_LEVEL="VERBOSE")


def test_log_level_is_normalized() -> None:
    assert build(LOG_LEVEL="debug").log_level == "DEBUG"


@pytest.mark.parametrize(("value", "expected"), [("1", True), ("yes", True), ("0", False)])
def test_allow_prod_writes_parsing(value: str, expected: bool) -> None:
    assert build(ALLOW_PROD_WRITES=value).allow_prod_writes is expected


def test_invalid_boolean_is_rejected() -> None:
    with pytest.raises(ConfigError, match="ALLOW_PROD_WRITES"):
        build(ALLOW_PROD_WRITES="maybe")


# --- wymagania uruchamiane warunkowo ----------------------------------------
def test_credentials_are_required_only_when_asked() -> None:
    config = build()  # budowa bez sekretów jest dozwolona (np. raport z bazy demo)
    with pytest.raises(ConfigError, match="ALLEGRO_CLIENT_ID"):
        config.require_allegro_credentials()

    complete = build(ALLEGRO_CLIENT_ID="id", ALLEGRO_CLIENT_SECRET="secret")
    assert complete.require_allegro_credentials() == ("id", "secret")


def test_prod_writes_are_blocked_by_default() -> None:
    build().require_write_permission()  # sandbox: brak wyjątku

    prod = build(ALLEGRO_ENV="prod")
    with pytest.raises(ConfigError, match="ALLOW_PROD_WRITES"):
        prod.require_write_permission()

    build(ALLEGRO_ENV="prod", ALLOW_PROD_WRITES="1").require_write_permission()


# --- redakcja logów ---------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("Authorization: Bearer abcdef123456", "abcdef123456"),
        ("access_token=abc123", "abc123"),
        ("refresh_token=def456", "def456"),
        ("client_secret=supersecret", "supersecret"),
        ("api_key=key12345", "key12345"),
        (
            "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signature123",
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0",
        ),
    ],
)
def test_redact_masks_secrets(raw: str, secret: str) -> None:
    cleaned = redact(raw)
    assert secret not in cleaned
    assert "***" in cleaned


def test_redact_keeps_ordinary_text() -> None:
    text = "Zapisano 12 snapshotów dla oferty 123"
    assert redact(text) == text


def test_logging_filter_masks_secret_in_stream() -> None:
    buffer = io.StringIO()
    root = logging.getLogger()
    previous_handlers = list(root.handlers)
    previous_level = root.level
    try:
        logger = setup_logging("INFO", stream=buffer)
        logger.info("Authorization: Bearer topsecret12345")
        logger.warning("client_secret=abcdef")
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
        for handler in previous_handlers:
            root.addHandler(handler)
        root.setLevel(previous_level)

    output = buffer.getvalue()
    assert "topsecret12345" not in output
    assert "abcdef" not in output
    assert "***" in output


def test_setup_logging_rejects_invalid_level() -> None:
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        setup_logging("NOT_A_LEVEL", stream=io.StringIO())


def test_redaction_filter_survives_unformattable_record() -> None:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "value %d", ("nie-liczba",), None)
    assert RedactionFilter().filter(record) is True  # nie może wywrócić logowania


def test_from_env_uses_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLEGRO_ENV", "prod")
    monkeypatch.setenv("ALLOW_PROD_WRITES", "1")
    config = Config.from_env(load_env_file=False)
    assert config.env == "prod"
    assert config.allow_prod_writes is True


# --- sekrety Streamlita (Cloud) ---------------------------------------------
def test_from_env_falls_back_to_streamlit_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_module,
        "_streamlit_secrets",
        lambda: {
            "ALLEGRO_CLIENT_ID": "z-sekretow",
            "ALLEGRO_CLIENT_SECRET": "sekret",
            "TOKEN_STORE_PATH": "data/tokens.json",
        },
    )
    for name in ("ALLEGRO_CLIENT_ID", "ALLEGRO_CLIENT_SECRET", "TOKEN_STORE_PATH"):
        monkeypatch.delenv(name, raising=False)

    config = Config.from_env(load_env_file=False)

    assert config.client_id == "z-sekretow"
    assert config.client_secret == "sekret"
    assert config.token_store_path == Path("data/tokens.json")


def test_process_environment_wins_over_streamlit_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_module, "_streamlit_secrets", lambda: {"ALLEGRO_CLIENT_ID": "z-sekretow"}
    )
    monkeypatch.setenv("ALLEGRO_CLIENT_ID", "z-env")

    assert Config.from_env(load_env_file=False).client_id == "z-env"


def test_streamlit_secrets_are_silent_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoSecrets:
        @property
        def secrets(self) -> dict[str, str]:
            raise RuntimeError("No secrets found.")

    monkeypatch.setitem(sys.modules, "streamlit", NoSecrets())
    monkeypatch.setattr(config_module, "_secrets_file_values", lambda: {})

    assert config_module._streamlit_secrets() == {}


def test_streamlit_secrets_keep_scalars_and_skip_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    class ScalarsAndTables:
        secrets = {"ALLEGRO_ENV": "prod", "ALLOW_PROD_WRITES": 1, "auth": {"x": "y"}}

    monkeypatch.setitem(sys.modules, "streamlit", ScalarsAndTables())

    assert config_module._streamlit_secrets() == {
        "ALLEGRO_ENV": "prod",
        "ALLOW_PROD_WRITES": "1",
    }


def test_streamlit_secrets_do_not_leak_into_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    class Promoting:
        """Streamlit przy parsowaniu sekretów nadpisuje `os.environ` — to cofamy."""

        @property
        def secrets(self) -> dict[str, str]:
            os.environ["LEAK_PROBE"] = "1"
            os.environ["ALLEGRO_ENV"] = "prod"
            return {"LEAK_PROBE": "1", "ALLEGRO_ENV": "prod"}

    monkeypatch.setitem(sys.modules, "streamlit", Promoting())
    monkeypatch.setenv("ALLEGRO_ENV", "sandbox")

    assert config_module._streamlit_secrets() == {"LEAK_PROBE": "1", "ALLEGRO_ENV": "prod"}
    assert "LEAK_PROBE" not in os.environ
    assert os.environ["ALLEGRO_ENV"] == "sandbox"


def test_streamlit_secret_names_are_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    class LowerCase:
        secrets = {"allegro_client_id": " z-duzych ", "Allegro_Env": "prod", "nested": {"a": 1}}

    monkeypatch.setitem(sys.modules, "streamlit", LowerCase())

    assert config_module._streamlit_secrets() == {
        "ALLEGRO_CLIENT_ID": "z-duzych",
        "ALLEGRO_ENV": "prod",
    }


def test_streamlit_secrets_fall_back_to_the_local_file(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoSecrets:
        @property
        def secrets(self) -> dict[str, str]:
            raise RuntimeError("No secrets found.")

    monkeypatch.setitem(sys.modules, "streamlit", NoSecrets())
    monkeypatch.setattr(
        config_module, "_secrets_file_values", lambda: {"allegro_env": "prod", "auth": {"x": "y"}}
    )

    assert config_module._streamlit_secrets() == {"ALLEGRO_ENV": "prod"}


def test_secrets_status_lists_key_names(monkeypatch: pytest.MonkeyPatch) -> None:
    class Stub:
        secrets = {"ALLEGRO_CLIENT_ID": "x", "ALLEGRO_CLIENT_SECRET": "y"}

    monkeypatch.setitem(sys.modules, "streamlit", Stub())

    status = config_module.secrets_status()

    assert "ALLEGRO_CLIENT_ID" in status
    assert "x" not in status  # diagnostyka nie może zdradzać wartości


def test_secrets_status_reports_unavailable_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoSecrets:
        @property
        def secrets(self) -> dict[str, str]:
            raise RuntimeError("No secrets found.")

    monkeypatch.setitem(sys.modules, "streamlit", NoSecrets())
    monkeypatch.setattr(config_module, "_secrets_file_values", lambda: {})

    assert "niedostępne" in config_module.secrets_status()


# --- DeepSeek ---------------------------------------------------------------
def test_deepseek_defaults_and_env() -> None:
    defaults = build()
    assert defaults.deepseek_api_key is None
    assert defaults.deepseek_model == config_module.DEFAULT_DEEPSEEK_MODEL
    assert defaults.deepseek_base_url == config_module.DEFAULT_DEEPSEEK_BASE_URL

    configured = build(
        DEEPSEEK_API_KEY="sk-test",
        DEEPSEEK_MODEL="deepseek-reasoner",
        DEEPSEEK_BASE_URL="https://proxy.example/v1",
    )
    assert configured.deepseek_api_key == "sk-test"
    assert configured.deepseek_model == "deepseek-reasoner"
    assert configured.deepseek_base_url == "https://proxy.example/v1"


def test_deepseek_key_required_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="DEEPSEEK_API_KEY"):
        build().require_deepseek_api_key()

    assert build(DEEPSEEK_API_KEY="sk-test").require_deepseek_api_key() == "sk-test"


def test_deepseek_key_is_read_from_streamlit_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        config_module, "_streamlit_secrets", lambda: {"DEEPSEEK_API_KEY": "sk-z-panelu"}
    )
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    assert Config.from_env(load_env_file=False).deepseek_api_key == "sk-z-panelu"


def test_redact_masks_sk_keys() -> None:
    key = "sk-0123456789abcdef0123456789abcdef"
    cleaned = redact(f"Authorization: Bearer {key}")
    assert key not in cleaned
    assert "***" in cleaned


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0.12", 0.12), ("0", 0.0), ("NaN", None), ("-1", None), ("inf", None), ("nie", None)],
)
def test_optional_deepseek_prices_ignore_invalid_rates(raw: str, expected: float | None) -> None:
    config = build(DEEPSEEK_INPUT_USD_PER_MILLION=raw, DEEPSEEK_OUTPUT_USD_PER_MILLION="1.5")
    assert config.deepseek_input_usd_per_million == expected
    assert config.deepseek_output_usd_per_million == 1.5
