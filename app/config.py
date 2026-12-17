"""Reads settings from .env and builds the ordered list of AI providers."""

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

logger = logging.getLogger("campus.config")

NEBIUS_URL = "https://api.tokenfactory.nebius.com/v1/"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GROQ_URL = "https://api.groq.com/openai/v1"

# (name, prefix of its .env variables, base URL), in the order we try them.
PROVIDER_ORDER = [
    ("nebius", "NEBIUS", NEBIUS_URL),
    ("gemini", "GEMINI", GEMINI_URL),
    ("groq", "GROQ", GROQ_URL),
]

DEFAULT_TIMEOUT_SECONDS = 20.0


class ConfigError(Exception):
    """The settings can't be used. The message says how to fix them."""


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str

    def __repr__(self) -> str:
        # Never show the key. Reprs end up in logs, error messages and debuggers.
        return (
            f"Provider(name={self.name!r}, base_url={self.base_url!r}, "
            f"api_key='***', model={self.model!r})"
        )


@dataclass(frozen=True)
class Settings:
    providers: list[Provider]
    timeout_seconds: float
    pdf_path: Path = Path("data/R22.pdf")
    index_dir: Path = Path("data/index")
    db_path: Path = Path("data/eduprime.db")
    # "vulnerable": the stage 3 lab build, local machine only. "hardened": stage 5.
    security_mode: str = "vulnerable"
    # Set only when deployed: the public host name (e.g. "campus-rag-guard.onrender.com").
    public_host: str | None = None
    # Placeholders for the lab and tests; the deployment points this at the verified file.
    contacts_path: Path = Path("data/contacts.json")


def check_public_deploy(settings: "Settings", contacts) -> None:
    """Refuse to serve the public unless it's safe to. Local runs aren't checked."""
    if not settings.public_host:
        return
    if settings.security_mode != "hardened":
        raise ConfigError("PUBLIC_HOST is set: a public deployment must use SECURITY_MODE=hardened.")
    placeholders = [c.email for c in contacts if c.email.lower().endswith(".example")]
    if placeholders:
        raise ConfigError(
            f"PUBLIC_HOST is set but data/contacts.json still has placeholder (.example) emails: "
            f"{', '.join(placeholders)}. Replace them with verified official contacts first."
        )


def load_settings(env: Mapping[str, str | None] | None = None) -> Settings:
    """Build Settings from `env`, or from .env plus real environment variables."""
    if env is None:
        # .env first; real environment variables override it.
        env = {**dotenv_values(".env"), **os.environ}

    providers = []
    for name, prefix, url in PROVIDER_ORDER:
        key = (env.get(f"{prefix}_API_KEY") or "").strip()
        model = (env.get(f"{prefix}_MODEL") or "").strip()
        if not key or not model:
            missing = f"{prefix}_API_KEY" if not key else f"{prefix}_MODEL"
            logger.warning("Skipping provider %s: %s is empty", name, missing)
            continue
        providers.append(Provider(name, url, key, model))

    if not providers:
        raise ConfigError(
            "No AI provider is configured. Copy .env.example to .env and fill in "
            "at least one API key and its model."
        )

    raw_timeout = (env.get("LLM_TIMEOUT_SECONDS") or "").strip()
    try:
        timeout = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT_SECONDS
    except ValueError:
        raise ConfigError(
            f"LLM_TIMEOUT_SECONDS must be a number of seconds, got {raw_timeout!r}."
        ) from None
    if timeout <= 0:
        raise ConfigError(f"LLM_TIMEOUT_SECONDS must be more than 0, got {raw_timeout!r}.")

    mode = (env.get("SECURITY_MODE") or "vulnerable").strip().lower()
    if mode not in ("vulnerable", "hardened"):
        raise ConfigError(f"SECURITY_MODE must be 'vulnerable' (local lab only) or 'hardened', got {mode!r}.")

    # Render sets RENDER_EXTERNAL_HOSTNAME to the service's own address; PUBLIC_HOST wins if both exist.
    public_host = (env.get("PUBLIC_HOST") or env.get("RENDER_EXTERNAL_HOSTNAME") or "").strip().lower() or None
    contacts_path = Path((env.get("CONTACTS_FILE") or "data/contacts.json").strip())
    return Settings(providers=providers, timeout_seconds=timeout, security_mode=mode, public_host=public_host,
                    contacts_path=contacts_path)
