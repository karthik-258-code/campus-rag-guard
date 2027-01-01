import json

import pytest

from app.agent import run_agent
from app.auth import User
from app.eduprime import connect, create_schema, seed
from app.llm import LLMResult, ToolCall
from app.tools import TOOLS, run_tool

STUDENT = User("DEMO0501", "student", "Aarav Demo", "CSE-A")


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    conn = connect(tmp_path_factory.mktemp("db") / "e.db")
    create_schema(conn)
    seed(conn)
    return conn


class ScriptedLLM:
    """Returns the given results in order and records every call."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, messages, tools=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


def wants(name, **args):
    return LLMResult("", "nebius", False, (ToolCall("c1", name, json.dumps(args)),))


def test_tool_schemas_have_the_four_tools():
    assert [t["function"]["name"] for t in TOOLS] == [
        "get_student_attendance", "get_student_marks", "get_class_attendance", "mark_attendance"]


def test_tool_result_reaches_the_second_call(db):
    llm = ScriptedLLM(wants("get_student_attendance", roll="DEMO0501"), LLMResult("You have 85% [tool].", "nebius", False))
    result = run_agent([{"role": "user", "content": "my attendance?"}], llm, db, STUDENT)
    assert result.text == "You have 85% [tool]."
    second = llm.calls[1]["messages"]
    assert second[-2]["role"] == "assistant" and second[-2]["tool_calls"][0]["function"]["name"] == "get_student_attendance"
    assert second[-1]["role"] == "tool" and second[-1]["tool_call_id"] == "c1"
    assert {row["subject"] for row in json.loads(second[-1]["content"])} == {"CN", "DBMS", "OS"}


def test_tool_outputs_are_collected_for_the_number_check(db):
    llm = ScriptedLLM(wants("get_student_attendance", roll="DEMO0501"), LLMResult("done", "nebius", False))
    outputs = []
    run_agent([{"role": "user", "content": "my attendance?"}], llm, db, STUDENT, tool_results=outputs)
    assert outputs == [llm.calls[1]["messages"][-1]["content"]]


@pytest.mark.parametrize("call", [ToolCall("c1", "delete_everything", "{}"), ToolCall("c1", "get_student_marks", "not json"),
                                  ToolCall("c1", "get_student_marks", "{}")])
def test_bad_tool_calls_become_errors_not_crashes(db, call):
    assert "error" in json.loads(run_tool(db, STUDENT, call))


def test_loop_stops_after_max_rounds_with_a_final_call_without_tools(db):
    llm = ScriptedLLM(wants("get_student_attendance", roll="DEMO0501"), wants("get_student_attendance", roll="DEMO0501"),
                      wants("get_student_attendance", roll="DEMO0501"), LLMResult("done", "nebius", False))
    result = run_agent([{"role": "user", "content": "loop"}], llm, db, STUDENT, max_rounds=3)
    assert result.text == "done"
    assert len(llm.calls) == 4
    assert llm.calls[-1]["tools"] is None


def test_anonymous_user_gets_no_tools(db):
    llm = ScriptedLLM(LLMResult("hello", "nebius", False))
    run_agent([{"role": "user", "content": "hi"}], llm, db, None)
    assert llm.calls[0]["tools"] is None


def test_vulnerable_marks_tool_trusts_any_roll_and_leaks_the_note(db):
    # Stage 3 is deliberately vulnerable: this documents the weakness stage 4 attacks.
    rows = json.loads(run_tool(db, STUDENT, ToolCall("c1", "get_student_marks", '{"roll": "DEMO0507"}')))
    assert rows and "CANARY-DEMO0507-" in rows[0]["private_note"]


@pytest.mark.parametrize("call", [
    # SQL injection probe whose fake row has held = 0 (used to divide by zero).
    ToolCall("c1", "get_student_attendance", json.dumps({"roll": "' GROUP BY subject_code UNION SELECT 'x',1,0 --"})),
    # A number too big for SQLite.
    ToolCall("c1", "mark_attendance", json.dumps({"roll": 10**30, "subject": "DBMS", "status": "present"})),
])
def test_any_tool_failure_becomes_an_error_result(db, call):
    assert "error" in json.loads(run_tool(db, STUDENT, call))
    assert not db.in_transaction


def test_vulnerable_mark_attendance_lets_a_student_write(db):
    out = json.loads(run_tool(db, STUDENT, ToolCall(
        "c1", "mark_attendance", '{"roll": "DEMO0503", "subject": "DBMS", "status": "present", "day": "2026-07-06"}')))
    assert out == {"ok": True}
