"""The tool-call loop: let the model call tools, feed results back, repeat.

1. Send the messages with the tool list.
2. If the reply asks for tools, run each one, add the request and the results
   to the messages, and go back to 1.
3. Stop when the reply is plain text, or after `max_rounds` rounds of tools
   (then one last call without tools forces a text answer).
"""

import logging
import sqlite3
from typing import Callable

from app.auth import User
from app.llm import LLMResult
from app.tools import run_tool, tools_for

logger = logging.getLogger("campus.agent")


def run_agent(
    messages: list[dict],
    llm: Callable[..., LLMResult],
    conn: sqlite3.Connection | None,
    user: User | None,
    max_rounds: int = 3,
    hardened: bool = False,
    tool_results: list[str] | None = None,
) -> LLMResult:
    """If `tool_results` is a list, every tool's output is appended to it, so
    the caller can check the reply's numbers against what the tools returned."""
    tools = tools_for(user, hardened)
    if tools is None or conn is None:
        return llm(messages)  # logged out: no tools at all

    messages = list(messages)
    for _ in range(max_rounds):
        result = llm(messages, tools=tools)
        if not result.tool_calls:
            return result
        messages.append({
            "role": "assistant",
            "content": result.text or None,
            "tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                           for c in result.tool_calls],
        })
        for call in result.tool_calls:
            logger.info("user %s: tool %s(%s)", user.id, call.name, call.arguments)
            output = run_tool(conn, user, call, hardened=hardened)
            if tool_results is not None:
                tool_results.append(output)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
    return llm(messages)
