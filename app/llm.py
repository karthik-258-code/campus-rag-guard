"""Calls the AI providers in order and applies the fallback rules.

Rules (from the design):
  200 with an answer            -> return it
  200 with a refusal            -> return the refusal, do NOT try the next provider
  429, 5xx, timeout, no network -> try the next provider
  401 / 403                     -> try the next provider, log an error (fix the key)
  400                           -> stop; the same request would fail everywhere
  everyone failed               -> AllProvidersBusy
"""

import logging
from dataclasses import dataclass

import httpx

from app.config import Provider

logger = logging.getLogger("campus.llm")

REFUSAL_MESSAGE = "Sorry, I can't help with that request."


@dataclass(frozen=True)
class ToolCall:
    """The model asking our code to run a function. `arguments` is the model's
    JSON text, exactly as sent: our code decides whether and how to use it."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class LLMResult:
    text: str
    provider: str
    refused: bool
    tool_calls: tuple[ToolCall, ...] = ()


class AllProvidersBusy(Exception):
    """Every provider failed. `failures` lists (provider name, short reason)."""

    def __init__(self, failures: list[tuple[str, str]]):
        self.failures = failures
        summary = ", ".join(f"{name}: {reason}" for name, reason in failures)
        super().__init__(f"All AI providers failed ({summary or 'none configured'})")


class ProviderRejectedRequest(Exception):
    """A provider said our request itself is bad (HTTP 400)."""

    def __init__(self, provider: str):
        self.provider = provider
        super().__init__(f"{provider} rejected the request (HTTP 400)")


class _UnreadableReply(Exception):
    """A 200 reply that isn't in the shape we expect. Only used inside this file."""


def _chat_url(base_url: str) -> str:
    # Some base URLs end with "/" and some don't; make sure there is exactly one.
    return base_url.rstrip("/") + "/chat/completions"


def _read_tool_calls(raw) -> tuple[ToolCall, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise _UnreadableReply()
    calls = []
    for item in raw:
        function = item["function"]
        name, arguments = function["name"], function.get("arguments") or "{}"
        if not isinstance(item["id"], str) or not isinstance(name, str) or not isinstance(arguments, str):
            raise _UnreadableReply()
        calls.append(ToolCall(item["id"], name, arguments))
    return tuple(calls)


def _read_reply(response: httpx.Response) -> tuple[str, bool, tuple[ToolCall, ...]]:
    """Return (text, refused, tool_calls) from a 200 reply, or raise _UnreadableReply."""
    try:
        choice = response.json()["choices"][0]
        message = choice["message"]
        content = message.get("content") or ""
        finish_reason = choice.get("finish_reason")
        if isinstance(content, list):
            # Some providers send content as parts: [{"type": "text", "text": "..."}]
            content = "".join(part["text"] for part in content if part.get("type") == "text")
        if not isinstance(content, str):
            raise _UnreadableReply()
        tool_calls = _read_tool_calls(message.get("tool_calls"))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise _UnreadableReply() from None

    if tool_calls:
        return content, False, tool_calls  # asking for a tool is not a refusal
    if finish_reason == "content_filter" or not content.strip():
        return REFUSAL_MESSAGE, True, ()
    return content, False, ()


def chat(
    messages: list[dict],
    providers: list[Provider],
    client: httpx.Client,
    timeout: float,
    tools: list[dict] | None = None,
) -> LLMResult:
    """Send `messages` to each provider in order until one gives a usable reply.
    With `tools`, the model may answer with tool calls instead of text."""
    failures: list[tuple[str, str]] = []

    for provider in providers:
        body = {"model": provider.model, "messages": messages, "temperature": 0.2}
        if tools:
            body["tools"] = tools
        try:
            response = client.post(
                _chat_url(provider.base_url),
                headers={"Authorization": f"Bearer {provider.api_key}"},
                json=body,
                timeout=timeout,
            )
        # TimeoutException is a kind of TransportError, so it must be caught first.
        except httpx.TimeoutException:
            logger.warning("%s: no reply within %s seconds", provider.name, timeout)
            failures.append((provider.name, "timeout"))
            continue
        except httpx.TransportError as exc:
            # The error type (ConnectError, ProxyError...) says what broke. The
            # message is left out because it can contain the full request URL.
            logger.warning("%s: could not connect (%s)", provider.name, type(exc).__name__)
            failures.append((provider.name, "connection error"))
            continue

        status = response.status_code

        if status == 200:
            try:
                text, refused, tool_calls = _read_reply(response)
            except _UnreadableReply:
                logger.warning("%s: HTTP 200 but the reply could not be read", provider.name)
                failures.append((provider.name, "bad response"))
                continue
            logger.info("%s: answered (refused=%s, tool calls=%d)", provider.name, refused, len(tool_calls))
            return LLMResult(text=text, provider=provider.name, refused=refused, tool_calls=tool_calls)

        # Gemini answers a wrong key with 400 "Please pass a valid API key", not 401.
        # That's a key problem on our side, so treat it like 401 and fall back.
        bad_key_400 = status == 400 and "api key" in response.text.lower()

        if status == 400 and not bad_key_400:
            logger.warning("%s: rejected the request (400), not trying others", provider.name)
            raise ProviderRejectedRequest(provider.name)

        if status in (401, 403) or bad_key_400:
            logger.error(
                "%s: key rejected (HTTP %s). Check %s_API_KEY in .env",
                provider.name, status, provider.name.upper(),
            )
        else:
            logger.warning("%s: HTTP %s", provider.name, status)
        failures.append((provider.name, str(status)))

    raise AllProvidersBusy(failures)
