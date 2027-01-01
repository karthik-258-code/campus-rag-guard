import pytest
from fastapi.testclient import TestClient

from app.eduprime import connect, create_schema, seed
from app.llm import LLMResult
from app.main import create_app
from app.rag.index import build_index
from scripts.deploy_space import SPACE_FILES, build_space, secrets_from_env, space_host
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder


def test_space_host_follows_hugging_face_naming():
    assert space_host("Karthik-258-code/Campus_RAG.Guard") == "karthik-258-code-campus-rag-guard.hf.space"


def test_built_space_has_what_docker_needs_and_no_secrets(tmp_path):
    (tmp_path / "pdf").write_bytes(b"%PDF fake")
    out = build_space(tmp_path / "space", pdf=tmp_path / "pdf")
    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert {"Dockerfile", "README.md", "requirements.txt", "data/R22.pdf", "data/R22.sha256", "data/R22.chunks.sha256",
            "data/contacts.json", "app/main.py", "static/app.js"} <= names
    assert not any(n.startswith((".env", "tests/", "docs/", ".git")) or "__pycache__" in n for n in names)
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert "sdk: docker" in readme and "app_port: 7860" in readme


def test_deployed_contacts_are_the_verified_public_ones(tmp_path):
    from app.contacts import load_contacts
    out = build_space(tmp_path / "space", pdf=None)
    deployed = load_contacts(out / "data" / "contacts.json")
    emails = [c.email for c in deployed]
    # All copied from https://www.vnrvjiet.ac.in/contact (checked 2026-12-11).
    assert "postbox@vnrvjiet.ac.in" in emails and "grievanceredressal@vnrvjiet.in" in emails
    assert all(e.endswith(("@vnrvjiet.ac.in", "@vnrvjiet.in")) for e in emails)


def test_built_space_without_pdf_permission_has_no_pdf(tmp_path):
    out = build_space(tmp_path / "space", pdf=None)
    assert not (out / "data" / "R22.pdf").exists()


def test_secrets_are_only_provider_keys_and_models():
    env = {"NEBIUS_API_KEY": " k1 ", "NEBIUS_MODEL": "m1", "GROQ_API_KEY": "", "OTHER": "x", "SECURITY_MODE": "vulnerable"}
    assert secrets_from_env(env) == {"NEBIUS_API_KEY": "k1", "NEBIUS_MODEL": "m1"}


def test_space_files_list_matches_the_dockerfile():
    assert {"app", "scripts", "static", "requirements.txt", "Dockerfile"} <= set(SPACE_FILES)


@pytest.mark.parametrize("secure", [True, False])
def test_session_cookie_secure_flag(tmp_path, secure):
    conn = connect(tmp_path / "e.db")
    create_schema(conn)
    seed(conn)
    app = create_app(build_index(CHUNKS, FakeEmbedder(), "a" * 64), FakeEmbedder(),
                     lambda m, tools=None: LLMResult("x", "p", False), CONTACTS, conn=conn,
                     security_mode="hardened", secure_cookies=secure)
    cookie = TestClient(app).post("/api/login", json={"username": "DEMO0501", "password": "demo-student"}).headers["set-cookie"]
    assert ("secure" in cookie.lower()) is secure
