import pytest

from app.eduprime import connect, create_schema
from app.llm import LLMResult
from app.memory import forget, recent, remember
from app.rag.answer import answer_question
from app.rag.index import build_index
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "m.db")
    create_schema(conn)
    return conn


def test_recent_returns_oldest_first_and_limits(db):
    for n in range(5):
        remember(db, "s1", f"q{n}", f"a{n}")
    assert recent(db, "s1", turns=3) == [("q2", "a2"), ("q3", "a3"), ("q4", "a4")]


def test_sessions_are_isolated(db):
    remember(db, "s1", "mine", "x")
    remember(db, "s2", "theirs", "y")
    assert recent(db, "s1") == [("mine", "x")]


def test_forget_clears_one_session(db):
    remember(db, "s1", "q", "a")
    remember(db, "s2", "q", "a")
    forget(db, "s1")
    assert recent(db, "s1") == [] and recent(db, "s2") == [("q", "a")]


class Recorder:
    def __init__(self):
        self.messages = None

    def __call__(self, messages, tools=None):
        self.messages = messages
        return LLMResult("ok", "nebius", False)


def test_history_goes_into_the_prompt_before_the_sources():
    index = build_index(CHUNKS, FakeEmbedder(), "a" * 64)
    llm = Recorder()
    answer_question("what was my previous question", index, FakeEmbedder(), llm, CONTACTS,
                    history=[("what is the minimum attendance", "75% [1].")])
    roles = [m["role"] for m in llm.messages]
    assert roles == ["system", "user", "assistant", "user"]
    assert llm.messages[1]["content"] == "what is the minimum attendance"
    assert llm.messages[2]["content"] == "75% [1]."


def test_search_uses_the_previous_question_too():
    index = build_index(CHUNKS, FakeEmbedder(), "a" * 64)
    llm = Recorder()
    answer_question("can i ask for permission", index, FakeEmbedder(), llm, CONTACTS, k=1,
                    history=[("students need 75 percent attendance in aggregate", "yes")])
    assert "75 percent attendance" in llm.messages[-1]["content"]  # the attendance chunk was found
