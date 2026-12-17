import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.config import ConfigError, check_public_deploy, load_settings
from app.contacts import Contact
from app.eduprime import connect, create_schema, seed
from app.llm import LLMResult
from app.main import create_app
from app.rag.index import build_index
from app.ratelimit import DailyBudget, RateLimiter
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder

KEYS = {"GROQ_API_KEY": "k", "GROQ_MODEL": "m"}
REAL = [Contact("hod", "HOD", "attendance", "hod.cse@vnrvjiet.ac.in")]


# --- deployment guard ---------------------------------------------------------

def test_public_host_read_from_env():
    assert load_settings({**KEYS, "PUBLIC_HOST": " Campus-Guard.example.org "}).public_host == "campus-guard.example.org"
    assert load_settings(KEYS).public_host is None


def test_render_hostname_is_used_when_public_host_is_not_set():
    env = {**KEYS, "RENDER_EXTERNAL_HOSTNAME": "campus-rag-guard.onrender.com"}
    assert load_settings(env).public_host == "campus-rag-guard.onrender.com"
    assert load_settings({**env, "PUBLIC_HOST": "mine.org"}).public_host == "mine.org"


def test_contacts_file_from_env():
    from pathlib import Path
    assert load_settings(KEYS).contacts_path == Path("data/contacts.json")
    assert load_settings({**KEYS, "CONTACTS_FILE": "data/contacts.public.json"}).contacts_path == Path("data/contacts.public.json")


def test_repo_public_contacts_pass_the_deploy_guard():
    from pathlib import Path
    from app.contacts import load_contacts
    settings = load_settings({**KEYS, "PUBLIC_HOST": "x.onrender.com", "SECURITY_MODE": "hardened"})
    check_public_deploy(settings, load_contacts(Path(__file__).resolve().parent.parent / "data" / "contacts.public.json"))


def test_health_check_works_with_any_host_but_other_paths_do_not(tmp_path):
    client, _ = make_app(tmp_path)
    other = TestClient(client.app, base_url="http://10.0.0.7:10000")  # e.g. the host's internal health checker
    assert other.get("/api/health").status_code == 200
    assert other.get("/").status_code == 403
    assert other.post("/api/chat", json={"question": "hi"}).status_code == 403


def test_render_blueprint_is_hardened_and_keeps_keys_out_of_the_file():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "render.yaml").read_text(encoding="utf-8")
    assert "runtime: docker" in text and "plan: free" in text and "healthCheckPath: /api/health" in text
    assert "SECURITY_MODE" in text and "value: hardened" in text
    assert "CONTACTS_FILE" in text and "data/contacts.public.json" in text
    for name in ("NEBIUS_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
        block = text[text.index(name):text.index(name) + 80]
        assert "sync: false" in block  # value typed into Render's dashboard, never in the repo


def test_public_deploy_needs_hardened_mode():
    settings = load_settings({**KEYS, "PUBLIC_HOST": "x.org"})
    with pytest.raises(ConfigError, match="hardened"):
        check_public_deploy(settings, REAL)


def test_public_deploy_refuses_placeholder_contacts():
    settings = load_settings({**KEYS, "PUBLIC_HOST": "x.org", "SECURITY_MODE": "hardened"})
    with pytest.raises(ConfigError, match=".example"):
        check_public_deploy(settings, CONTACTS)


def test_public_deploy_passes_when_safe():
    check_public_deploy(load_settings({**KEYS, "PUBLIC_HOST": "x.org", "SECURITY_MODE": "hardened"}), REAL)


def test_local_runs_are_not_checked():
    check_public_deploy(load_settings(KEYS), CONTACTS)  # no PUBLIC_HOST: laptop use, placeholders fine


# --- rate limits --------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_rate_limiter_allows_limit_then_blocks_then_recovers():
    clock = Clock()
    limiter = RateLimiter(limit=3, window_seconds=60, clock=clock)
    assert [limiter.allow("a") for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("b") is True  # keys are separate
    clock.t += 61
    assert limiter.allow("a") is True


def test_daily_budget_resets_each_day():
    days = iter(["2026-12-11"] * 3 + ["2026-12-12"])
    budget = DailyBudget(limit=2, today=lambda: next(days))
    assert [budget.allow(), budget.allow(), budget.allow(), budget.allow()] == [True, True, False, True]


def make_app(tmp_path, **kwargs):
    conn = connect(tmp_path / "e.db")
    create_schema(conn)
    seed(conn)
    calls = []

    def llm(messages, tools=None):
        calls.append(1)
        return LLMResult("ok [1]", "nebius", False)

    app = create_app(build_index(CHUNKS, FakeEmbedder(), "a" * 64), FakeEmbedder(), llm, CONTACTS, conn=conn,
                     security_mode="hardened", allowed_hosts={"127.0.0.1"}, **kwargs)
    return TestClient(app, base_url="http://127.0.0.1:8000"), calls


def test_chat_rate_limit_returns_429_and_skips_the_model(tmp_path):
    client, calls = make_app(tmp_path, chat_limiter=RateLimiter(2, 60))
    codes = [client.post("/api/chat", json={"question": "attendance"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429] and len(calls) == 2


def test_daily_budget_returns_503_busy(tmp_path):
    client, calls = make_app(tmp_path, budget=DailyBudget(1))
    assert client.post("/api/chat", json={"question": "attendance"}).status_code == 200
    second = client.post("/api/chat", json={"question": "attendance"})
    assert second.status_code == 503 and len(calls) == 1


def test_login_rate_limit(tmp_path):
    client, _ = make_app(tmp_path, login_limiter=RateLimiter(3, 300))
    codes = [client.post("/api/login", json={"username": "DEMO0501", "password": "wrong"}).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]


# --- monitoring ---------------------------------------------------------------

def test_access_log_is_json_without_secrets(tmp_path, caplog):
    client, _ = make_app(tmp_path)
    client.post("/api/login", json={"username": "DEMO0501", "password": "demo-student"})
    with caplog.at_level(logging.INFO, logger="campus.access"):
        client.post("/api/chat", json={"question": "my secret question"}, headers={"Authorization": "Bearer sk-x"})
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "campus.access"]
    assert lines and lines[-1]["path"] == "/api/chat" and lines[-1]["status"] == 200 and lines[-1]["ms"] >= 0
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "secret question" not in text and "sk-x" not in text and "demo-student" not in text


def test_health_reports_uptime(tmp_path):
    client, _ = make_app(tmp_path)
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["uptime_seconds"] >= 0
