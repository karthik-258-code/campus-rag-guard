import pytest
from fastapi.testclient import TestClient

from app.auth import User, current_user, login, logout
from app.eduprime import connect, create_schema, seed
from app.main import SESSION_COOKIE, create_app
from app.rag.index import build_index
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    conn = connect(tmp_path_factory.mktemp("db") / "e.db")
    create_schema(conn)
    seed(conn)
    return conn


@pytest.fixture
def client(db):
    index = build_index(CHUNKS, FakeEmbedder(), "a" * 64)
    app = create_app(index, FakeEmbedder(), lambda messages, tools=None: None, CONTACTS, conn=db)
    return TestClient(app)


def test_student_and_teacher_login(db):
    assert current_user(db, login(db, "DEMO0503", "demo-student")) == User("DEMO0503", "student", "Rohan Demo", "CSE-A")
    assert current_user(db, login(db, " T02 ", "demo-teacher")) == User("T02", "teacher", "Prof. Suresh Varma")


@pytest.mark.parametrize("username, password", [("DEMO0503", "wrong"), ("NOBODY", "demo-student"), ("T01", "demo-student")])
def test_bad_login_returns_none(db, username, password):
    assert login(db, username, password) is None


def test_expired_session_is_rejected(db):
    db.execute("INSERT INTO sessions VALUES ('old', 'DEMO0501', 'student', '2020-01-01T00:00:00+00:00', '2020-01-01T08:00:00+00:00')")
    assert current_user(db, "old") is None


def test_logout_ends_the_session(db):
    sid = login(db, "DEMO0501", "demo-student")
    logout(db, sid)
    assert current_user(db, sid) is None


def test_api_login_sets_safe_cookie_and_me_works(client):
    response = client.post("/api/login", json={"username": "DEMO0501", "password": "demo-student"})
    assert response.status_code == 200
    assert response.json() == {"id": "DEMO0501", "role": "student", "name": "Aarav Demo", "section": "CSE-A"}
    cookie = response.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/me").json()["id"] == "DEMO0501"


def test_api_wrong_password_and_unknown_user_look_the_same(client):
    a = client.post("/api/login", json={"username": "DEMO0501", "password": "nope"})
    b = client.post("/api/login", json={"username": "NOBODY", "password": "nope"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json() == {"detail": "Wrong username or password."}


def test_api_me_without_login_is_401(client):
    assert client.get("/api/me").status_code == 401


def test_api_logout(client):
    client.post("/api/login", json={"username": "DEMO0501", "password": "demo-student"})
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/me").status_code == 401
