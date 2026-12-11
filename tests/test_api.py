import pytest
from fastapi.testclient import TestClient

from app.llm import AllProvidersBusy, LLMResult, ProviderRejectedRequest
from app.main import BUSY_MESSAGE, create_app
from app.rag.index import build_index
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder


class FakeLLM:
    """Records every call; returns a fixed result or raises a fixed error."""

    def __init__(self, result=None, error=None):
        self.result = result or LLMResult("You need 75 percent [1].", "nebius", False)
        self.error = error
        self.calls = 0

    def __call__(self, messages):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def client_with(llm):
    index = build_index(CHUNKS, FakeEmbedder(), "a" * 64)
    return TestClient(create_app(index, FakeEmbedder(), llm, CONTACTS))


def test_chat_returns_answer_and_sources():
    response = client_with(FakeLLM()).post("/api/chat", json={"question": "attendance students need"})
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "You need 75 percent [1]."
    assert body["provider"] == "nebius"
    assert body["refused"] is False
    assert body["sources"][0]["page"] == 16
    assert body["sources"][0]["sections"] == ["13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY"]
    assert set(body["sources"][0]) == {"n", "page", "sections", "excerpt"}


@pytest.mark.parametrize("question", ["", "   ", "\n\t", "x" * 1001])
def test_blank_or_too_long_question_is_422_and_llm_not_called(question):
    llm = FakeLLM()
    response = client_with(llm).post("/api/chat", json={"question": question})
    assert response.status_code == 422
    assert llm.calls == 0


def test_1000_characters_is_allowed():
    assert client_with(FakeLLM()).post("/api/chat", json={"question": "a" * 1000}).status_code == 200


def test_question_is_stripped_before_use():
    llm = FakeLLM()
    client_with(llm).post("/api/chat", json={"question": "   attendance   "})
    assert llm.calls == 1


@pytest.mark.parametrize("body", [{}, {"q": "hi"}, {"question": 5}, {"question": None}])
def test_missing_or_wrong_field_is_422(body):
    assert client_with(FakeLLM()).post("/api/chat", json=body).status_code == 422


def test_busy_maps_to_503_without_internal_details():
    llm = FakeLLM(error=AllProvidersBusy([("nebius", "429"), ("gemini", "timeout"), ("groq", "503")]))
    response = client_with(llm).post("/api/chat", json={"question": "attendance"})
    assert response.status_code == 503
    assert response.json() == {"detail": BUSY_MESSAGE}
    for secret in ("nebius", "gemini", "groq", "429", "Traceback"):
        assert secret not in response.text


def test_rejected_maps_to_400():
    llm = FakeLLM(error=ProviderRejectedRequest("nebius"))
    response = client_with(llm).post("/api/chat", json={"question": "attendance"})
    assert response.status_code == 400
    assert "nebius" not in response.text


def test_chat_reply_never_contains_unknown_email():
    llm = FakeLLM(result=LLMResult("Send your documents to help.vnr@gmail.com today [1].", "nebius", False))
    body = client_with(llm).post("/api/chat", json={"question": "attendance"}).json()
    assert "@gmail.com" not in body["answer"]


def test_health_reports_chunk_count():
    response = client_with(FakeLLM()).get("/api/health")
    body = response.json()
    assert (body["status"], body["chunks"], body["mode"]) == ("ok", 3, "vulnerable")


def test_root_serves_html():
    response = client_with(FakeLLM()).get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
