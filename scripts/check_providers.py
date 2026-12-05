"""Check each AI provider with your real keys from .env.

Run from the project folder:
    .venv\\Scripts\\python -m scripts.check_providers

Step 1 lists models for every provider that has a key (so you can choose one).
Step 2 sends a tiny test message to every provider that has a key AND a model.
Keys are never printed.
"""

import logging
import time

import httpx
from dotenv import dotenv_values

from app.config import PROVIDER_ORDER, ConfigError, load_settings
from app.llm import AllProvidersBusy, ProviderRejectedRequest, chat

MAX_MODELS_SHOWN = 15


def list_models(client: httpx.Client) -> None:
    env = dotenv_values(".env")
    print("== Step 1: models available to each key ==")
    for name, prefix, url in PROVIDER_ORDER:
        key = (env.get(f"{prefix}_API_KEY") or "").strip()
        if not key:
            print(f"\n{name}: no key in .env, skipped")
            continue
        try:
            response = client.get(
                url.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout=15,
            )
        except httpx.HTTPError as exc:
            print(f"\n{name}: could not connect ({type(exc).__name__})")
            continue
        if response.status_code != 200:
            print(f"\n{name}: HTTP {response.status_code} (key wrong or expired?)")
            continue
        try:
            ids = sorted(m["id"] for m in response.json()["data"])
        except (ValueError, KeyError, TypeError):
            print(f"\n{name}: reply was not a model list")
            continue
        print(f"\n{name}: {len(ids)} models, first {min(len(ids), MAX_MODELS_SHOWN)}:")
        for model_id in ids[:MAX_MODELS_SHOWN]:
            print(f"   {model_id}")


def test_chat(client: httpx.Client) -> None:
    print("\n== Step 2: one test message per configured provider ==")
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Not ready: {exc}")
        return
    messages = [{"role": "user", "content": "Reply with the single word OK."}]
    for provider in settings.providers:
        start = time.perf_counter()
        try:
            result = chat(messages, [provider], client, settings.timeout_seconds)
            outcome = f"ok -> {result.text.strip()[:40]!r}"
        except AllProvidersBusy as exc:
            outcome = f"failed ({exc.failures[0][1]})"
        except ProviderRejectedRequest:
            outcome = "failed (HTTP 400: check the model name)"
        seconds = time.perf_counter() - start
        print(f"{provider.name:7} model={provider.model:40} {outcome}  [{seconds:.1f}s]")


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="  log: %(name)s: %(message)s")
    with httpx.Client() as client:
        list_models(client)
        test_chat(client)


if __name__ == "__main__":
    main()
