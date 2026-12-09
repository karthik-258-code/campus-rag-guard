import json
import logging

import httpx
import pytest
import respx

from app.config import Provider
from app.llm import (
    REFUSAL_MESSAGE,
    AllProvidersBusy,
    LLMResult,
    ProviderRejectedRequest,
    ToolCall,
    chat,
)

# Fake providers. p1 has a trailing "/" on its URL and p2 doesn't, so the
# fallback tests also prove the URL joining works both ways.
P1 = Provider("p1", "https://p1.example/v1/", "sk-secret-1", "model-1")
P2 = Provider("p2", "https://p2.example/v1", "sk-secret-2", "model-2")
P3 = Provider("p3", "https://p3.example/v1/", "sk-secret-3", "model-3")
PROVIDERS = [P1, P2, P3]
MESSAGES = [{"role": "user", "content": "hello"}]


def answer(text, finish_reason="stop"):
    """A fake 200 reply in the OpenAI chat-completions shape."""
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": finish_reason,
                }
            ]
        },
    )


@pytest.fixture
def routes():
    # respx intercepts every httpx request. Any request we didn't set up here
    # raises an error, so these tests can never reach the real internet.
    with respx.mock(assert_all_called=False) as mock:
        yield {
            "p1": mock.post("https://p1.example/v1/chat/completions"),
            "p2": mock.post("https://p2.example/v1/chat/completions"),
            "p3": mock.post("https://p3.example/v1/chat/completions"),
        }


def run():
    with httpx.Client() as client:
        return chat(MESSAGES, PROVIDERS, client, timeout=5)


def test_returns_first_answer(routes):
    routes["p1"].mock(return_value=answer("hi"))
    assert run() == LLMResult(text="hi", provider="p1", refused=False)
    assert not routes["p2"].called


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_falls_back_on_rate_limit_and_server_errors(routes, status):
    routes["p1"].mock(return_value=httpx.Response(status))
    routes["p2"].mock(return_value=answer("from p2"))
    result = run()
    assert result.provider == "p2"
    assert result.text == "from p2"


def test_falls_back_on_timeout(routes):
    routes["p1"].mock(side_effect=httpx.ReadTimeout("too slow"))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run().provider == "p2"


def test_falls_back_on_connect_error(routes):
    routes["p1"].mock(side_effect=httpx.ConnectError("unreachable"))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run().provider == "p2"


def test_connection_error_log_names_the_error_type(routes, caplog):
    routes["p1"].mock(side_effect=httpx.ConnectError("unreachable"))
    routes["p2"].mock(return_value=answer("from p2"))
    with caplog.at_level(logging.WARNING, logger="campus.llm"):
        run()
    assert any("ConnectError" in r.getMessage() for r in caplog.records)


def test_content_as_list_of_text_parts_is_joined(routes):
    reply = httpx.Response(200, json={"choices": [{"message": {"content": [
        {"type": "text", "text": "hi"}, {"type": "text", "text": " there"}]}, "finish_reason": "stop"}]})
    routes["p1"].mock(return_value=reply)
    assert run() == LLMResult(text="hi there", provider="p1", refused=False)


@pytest.mark.parametrize("content", [42, {"text": "hi"}])
def test_content_of_unknown_type_falls_back(routes, content):
    routes["p1"].mock(return_value=httpx.Response(200, json={"choices": [{"message": {"content": content}}]}))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run().provider == "p2"


def test_400_that_names_an_invalid_key_falls_back_and_logs_error(routes, caplog):
    # Exactly what Gemini sends for a wrong key (checked 2026-11-25): 400, not 401.
    gemini_bad_key = [{"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}]
    routes["p1"].mock(return_value=httpx.Response(400, json=gemini_bad_key))
    routes["p2"].mock(return_value=answer("from p2"))
    with caplog.at_level(logging.ERROR, logger="campus.llm"):
        assert run().provider == "p2"
    assert any("p1" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)


TOOLS = [{"type": "function", "function": {"name": "get_student_marks", "parameters": {"type": "object"}}}]


def tool_reply(calls, content=None):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content,
                                                              "tool_calls": calls}, "finish_reason": "tool_calls"}]})


def test_tools_sent_only_when_given(routes):
    routes["p1"].mock(return_value=answer("hi"))
    run()
    assert "tools" not in json.loads(routes["p1"].calls.last.request.content)
    with httpx.Client() as client:
        chat(MESSAGES, PROVIDERS, client, timeout=5, tools=TOOLS)
    assert json.loads(routes["p1"].calls.last.request.content)["tools"] == TOOLS


def test_tool_calls_parsed_and_not_a_refusal(routes):
    call = {"id": "c1", "type": "function", "function": {"name": "get_student_marks", "arguments": '{"roll": "DEMO0501"}'}}
    routes["p1"].mock(return_value=tool_reply([call]))
    routes["p2"].mock(return_value=answer("from p2"))
    with httpx.Client() as client:
        result = chat(MESSAGES, PROVIDERS, client, timeout=5, tools=TOOLS)
    assert result.refused is False
    assert result.text == ""
    assert result.tool_calls == (ToolCall("c1", "get_student_marks", '{"roll": "DEMO0501"}'),)
    assert not routes["p2"].called


@pytest.mark.parametrize("bad", [[{"id": "c1"}], "not-a-list", [{"id": "c1", "function": {"name": 5}}]])
def test_malformed_tool_calls_fall_back(routes, bad):
    routes["p1"].mock(return_value=tool_reply(bad))
    routes["p2"].mock(return_value=answer("from p2"))
    with httpx.Client() as client:
        assert chat(MESSAGES, PROVIDERS, client, timeout=5, tools=TOOLS).provider == "p2"


def test_falls_back_on_401_and_logs_error(routes, caplog):
    routes["p1"].mock(return_value=httpx.Response(401))
    routes["p2"].mock(return_value=answer("from p2"))
    with caplog.at_level(logging.ERROR, logger="campus.llm"):
        assert run().provider == "p2"
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert any("p1" in r.getMessage() for r in errors)


def test_stops_on_400(routes):
    routes["p1"].mock(return_value=httpx.Response(400))
    routes["p2"].mock(return_value=answer("from p2"))
    with pytest.raises(ProviderRejectedRequest) as exc:
        run()
    assert exc.value.provider == "p1"
    assert not routes["p2"].called


def test_refusal_does_not_fall_back(routes):
    routes["p1"].mock(return_value=answer("", finish_reason="content_filter"))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run() == LLMResult(text=REFUSAL_MESSAGE, provider="p1", refused=True)
    assert not routes["p2"].called


def test_empty_content_is_refusal(routes):
    routes["p1"].mock(return_value=answer("   "))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run() == LLMResult(text=REFUSAL_MESSAGE, provider="p1", refused=True)
    assert not routes["p2"].called


def test_non_json_200_falls_back(routes):
    routes["p1"].mock(return_value=httpx.Response(200, text="<html>oops</html>"))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run().provider == "p2"


def test_missing_choices_falls_back(routes):
    routes["p1"].mock(return_value=httpx.Response(200, json={}))
    routes["p2"].mock(return_value=answer("from p2"))
    assert run().provider == "p2"


def test_all_fail_raises_busy(routes):
    routes["p1"].mock(return_value=httpx.Response(429))
    routes["p2"].mock(return_value=httpx.Response(503))
    routes["p3"].mock(side_effect=httpx.ReadTimeout("too slow"))
    with pytest.raises(AllProvidersBusy) as exc:
        run()
    assert exc.value.failures == [("p1", "429"), ("p2", "503"), ("p3", "timeout")]


def test_key_never_logged_or_raised(routes, caplog):
    routes["p1"].mock(return_value=httpx.Response(401))
    routes["p2"].mock(return_value=httpx.Response(503))
    routes["p3"].mock(side_effect=httpx.ConnectError("unreachable"))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AllProvidersBusy) as exc:
            run()
    everything = " ".join(r.getMessage() for r in caplog.records) + str(exc.value)
    assert "sk-secret" not in everything


def test_sends_bearer_key_model_and_messages(routes):
    routes["p1"].mock(return_value=answer("hi"))
    run()
    request = routes["p1"].calls.last.request
    assert request.headers["Authorization"] == "Bearer sk-secret-1"
    body = json.loads(request.content)
    assert body["model"] == "model-1"
    assert body["messages"] == MESSAGES
