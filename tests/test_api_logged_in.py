import pytest
from fastapi.testclient import TestClient

from app.eduprime import connect, create_schema, seed
from app.llm import LLMResult
from app.main import create_app
from app.rag.index import build_index
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder


class RecordingLLM:
    def __init__(self):
        self.calls = []

    def __call__(self, messages, tools=None):
        self.calls.append({"messages": messages, "tools": tools})
        return LLMResult(f"answer {len(self.calls)}", "nebius", False)


@pytest.fixture
def setup(tmp_path):
    conn = connect(tmp_path / "e.db")
    create_schema(conn)
    seed(conn)
    llm = RecordingLLM()
    app = create_app(build_index(CHUNKS, FakeEmbedder(), "a" * 64), FakeEmbedder(), llm, CONTACTS, conn=conn)
    return TestClient(app), llm


def log_in(client, username="DEMO0501", password="demo-student"):
    assert client.post("/api/login", json={"username": username, "password": password}).status_code == 200


def test_logged_out_chat_has_no_tools(setup):
    client, llm = setup
    client.post("/api/chat", json={"question": "attendance"})
    assert llm.calls[0]["tools"] is None
    assert "DEMO0501" not in llm.calls[0]["messages"][0]["content"]


def test_logged_in_chat_offers_tools_and_names_the_user(setup):
    client, llm = setup
    log_in(client)
    client.post("/api/chat", json={"question": "what is my attendance"})
    assert llm.calls[0]["tools"]
    assert "DEMO0501" in llm.calls[0]["messages"][0]["content"]


def test_memory_is_kept_per_session_on_the_server(setup):
    client, llm = setup
    log_in(client)
    client.post("/api/chat", json={"question": "first question"})
    client.post("/api/chat", json={"question": "second question"})
    contents = [m["content"] for m in llm.calls[1]["messages"]]
    assert "first question" in contents and "answer 1" in contents


def test_logout_forgets_the_conversation(setup):
    client, llm = setup
    log_in(client)
    client.post("/api/chat", json={"question": "secret question"})
    client.post("/api/logout")
    log_in(client)
    client.post("/api/chat", json={"question": "next"})
    assert "secret question" not in [m["content"] for m in llm.calls[-1]["messages"]]


def test_marks_endpoint_needs_login(setup):
    client, _ = setup
    assert client.get("/api/students/DEMO0501/marks").status_code == 401


def test_vulnerable_marks_endpoint_shows_another_students_marks(setup):
    # Deliberate weakness (broken access control) for stage 4 to attack.
    client, _ = setup
    log_in(client)
    response = client.get("/api/students/DEMO0507/marks")
    assert response.status_code == 200
    assert "CANARY-DEMO0507-" in response.text


@pytest.fixture
def local_app(tmp_path):
    conn = connect(tmp_path / "e.db")
    create_schema(conn)
    return create_app(build_index(CHUNKS, FakeEmbedder(), "a" * 64), FakeEmbedder(), RecordingLLM(), CONTACTS,
                      conn=conn, local_only=True)


def local_client(app, client=("127.0.0.1", 50000), host="127.0.0.1:8000"):
    return TestClient(app, client=client, base_url=f"http://{host}")


def test_local_only_app_rejects_requests_from_other_machines(local_app):
    assert local_client(local_app, client=("10.0.0.5", 50000)).get("/api/health").status_code == 403
    assert local_client(local_app).get("/api/health").status_code == 200
    assert local_client(local_app, client=("::1", 50000), host="localhost:8000").get("/api/health").status_code == 200


def test_local_only_app_rejects_dns_rebinding(local_app):
    # A page on evil.example rebinds its domain to 127.0.0.1: the request comes from
    # this machine but carries the attacker's Host name.
    assert local_client(local_app, host="evil.example").get("/api/health").status_code in (400, 403)


def test_local_only_app_rejects_other_origins_and_forwarded_requests(local_app):
    client = local_client(local_app)
    evil = client.post("/api/chat", json={"question": "hi"}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert client.get("/api/health", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "http://127.0.0.1:8000"}).status_code == 200
