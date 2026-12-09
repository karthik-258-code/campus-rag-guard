import logging
from pathlib import Path

import pytest

from app.config import (
    GEMINI_URL,
    GROQ_URL,
    NEBIUS_URL,
    ConfigError,
    Provider,
    load_settings,
)

# A complete, fake configuration. Tests copy it and change one thing.
FULL = {
    "NEBIUS_API_KEY": "nebius-key",
    "NEBIUS_MODEL": "nebius-model",
    "GEMINI_API_KEY": "gemini-key",
    "GEMINI_MODEL": "gemini-model",
    "GROQ_API_KEY": "groq-key",
    "GROQ_MODEL": "groq-model",
}


def test_providers_in_fixed_order():
    settings = load_settings(FULL)
    assert [p.name for p in settings.providers] == ["nebius", "gemini", "groq"]
    assert [p.base_url for p in settings.providers] == [NEBIUS_URL, GEMINI_URL, GROQ_URL]
    assert settings.providers[0].api_key == "nebius-key"
    assert settings.providers[0].model == "nebius-model"


def test_provider_without_key_is_skipped(caplog):
    env = {**FULL, "GEMINI_API_KEY": ""}
    with caplog.at_level(logging.WARNING, logger="campus.config"):
        settings = load_settings(env)
    assert [p.name for p in settings.providers] == ["nebius", "groq"]
    assert any("gemini" in r.getMessage() for r in caplog.records)


def test_provider_without_model_is_skipped():
    env = {**FULL, "GROQ_MODEL": ""}
    settings = load_settings(env)
    assert [p.name for p in settings.providers] == ["nebius", "gemini"]


def test_key_whitespace_is_stripped():
    env = {**FULL, "NEBIUS_API_KEY": "  nebius-key \n"}
    assert load_settings(env).providers[0].api_key == "nebius-key"


def test_no_providers_raises():
    env = {name: "" for name in FULL}
    with pytest.raises(ConfigError) as exc:
        load_settings(env)
    assert ".env" in str(exc.value)


def test_repr_hides_key():
    provider = Provider("nebius", NEBIUS_URL, "secret-123", "some-model")
    assert "secret-123" not in repr(provider)
    assert "***" in repr(provider)


def test_security_mode_defaults_to_vulnerable():
    assert load_settings(FULL).security_mode == "vulnerable"


@pytest.mark.parametrize("mode", ["hardened", "off", ""])
def test_other_security_modes_rejected_for_now(mode):
    if mode == "":
        assert load_settings({**FULL, "SECURITY_MODE": ""}).security_mode == "vulnerable"
        return
    with pytest.raises(ConfigError):
        load_settings({**FULL, "SECURITY_MODE": mode})


def test_timeout_default():
    assert load_settings(FULL).timeout_seconds == 20.0


def test_timeout_from_env():
    assert load_settings({**FULL, "LLM_TIMEOUT_SECONDS": "7.5"}).timeout_seconds == 7.5


@pytest.mark.parametrize("bad", ["abc", "0", "-3"])
def test_invalid_timeout_raises(bad):
    with pytest.raises(ConfigError):
        load_settings({**FULL, "LLM_TIMEOUT_SECONDS": bad})


def test_default_paths():
    settings = load_settings(FULL)
    assert settings.pdf_path == Path("data/R22.pdf")
    assert settings.index_dir == Path("data/index")
