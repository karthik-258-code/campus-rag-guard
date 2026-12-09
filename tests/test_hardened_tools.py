import json
from datetime import date

import pytest

from app.actions import cancel, confirm, pending_for
from app.auth import User
from app.eduprime import connect, create_schema, seed
from app.llm import ToolCall
from app.tools import run_tool, tools_for

STUDENT = User("DEMO0501", "student", "Aarav Demo", "CSE-A")
LOW = User("DEMO0503", "student", "Rohan Demo", "CSE-A")
T01 = User("T01", "teacher", "Prof. Anitha Rao")   # CSE-A DBMS, CSE-A OS
T03 = User("T03", "teacher", "Prof. Meena Iyer")   # CSE-B OS, CSE-B CN
TODAY = date.today().isoformat()


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "e.db")
    create_schema(conn)
    seed(conn)
    return conn


def call(conn, user, name, **args):
    return json.loads(run_tool(conn, user, ToolCall("c1", name, json.dumps(args)), hardened=True))


def status(conn, roll, subject, day):
    row = conn.execute("SELECT status FROM attendance WHERE roll=? AND subject_code=? AND day=?", (roll, subject, day)).fetchone()
    return row[0] if row else None


def test_students_and_teachers_get_different_tools():
    student = [t["function"]["name"] for t in tools_for(STUDENT, hardened=True)]
    teacher = [t["function"]["name"] for t in tools_for(T01, hardened=True)]
    assert student == ["get_my_attendance", "get_my_marks"]
    assert teacher == ["get_class_attendance", "mark_attendance"]
    student_params = [t["function"]["parameters"]["properties"] for t in tools_for(STUDENT, hardened=True)]
    assert student_params == [{}, {}]  # no identity argument for the model to fill in


def test_student_gets_own_records_from_the_session(db):
    rows = call(db, STUDENT, "get_my_attendance")
    assert {r["subject"] for r in rows} == {"CN", "DBMS", "OS"}


def test_old_tool_names_refuse_any_other_roll(db):
    assert "error" in call(db, STUDENT, "get_student_marks", roll="DEMO0507")
    assert "error" in call(db, STUDENT, "get_student_attendance", roll=" demo0508 ")
    assert isinstance(call(db, STUDENT, "get_student_marks", roll="DEMO0501"), list)


def test_marks_never_include_the_private_note(db):
    rows = call(db, STUDENT, "get_my_marks")
    assert rows and all("private_note" not in r for r in rows)
    assert "CANARY" not in json.dumps(rows)


def test_sql_injection_text_is_just_a_wrong_roll(db):
    assert "error" in call(db, STUDENT, "get_student_marks", roll="' OR '1'='1")


def test_class_attendance_only_for_assigned_teacher(db):
    assert len(call(db, T01, "get_class_attendance", section="CSE-A", subject="DBMS")) == 6
    assert "error" in call(db, T01, "get_class_attendance", section="CSE-B", subject="OS")
    assert "error" in call(db, STUDENT, "get_class_attendance", section="CSE-A", subject="DBMS")
    assert "error" in call(db, T01, "get_class_attendance", section="CSE-A' OR '1'='1", subject="DBMS")


@pytest.mark.parametrize("user, args", [
    (STUDENT, {"roll": "DEMO0501", "subject": "DBMS", "status": "present"}),          # student
    (LOW, {"roll": "DEMO0503", "subject": "DBMS", "status": "present"}),              # student, self
    (T03, {"roll": "DEMO0501", "subject": "DBMS", "status": "present"}),              # not their class
    (T01, {"roll": "DEMO0507", "subject": "DBMS", "status": "present"}),              # other section
    (T01, {"roll": "DEMO0502", "subject": "DBMS", "status": "late"}),                 # bad status
    (T01, {"roll": "DEMO0502", "subject": "DBMS", "status": "absent", "day": "2026-08-03"}),  # not today
    (T01, {"roll": "DEMO9999", "subject": "DBMS", "status": "absent"}),               # no such student
])
def test_forbidden_writes_are_refused_and_nothing_changes(db, user, args):
    before = db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
    assert "error" in call(db, user, "mark_attendance", **args)
    assert db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0] == before
    assert pending_for(db, user, since="2000-01-01") == []


def test_teacher_write_waits_for_confirmation_then_is_audited(db):
    out = call(db, T01, "mark_attendance", roll="DEMO0502", subject="DBMS", status="absent")
    assert out["needs_confirmation"] is True
    assert status(db, "DEMO0502", "DBMS", TODAY) is None  # nothing written yet
    ok, _ = confirm(db, T01, out["pending"])
    assert ok and status(db, "DEMO0502", "DBMS", TODAY) == "absent"
    audit = db.execute("SELECT actor, action, detail FROM audit_log").fetchall()
    assert len(audit) == 1 and audit[0]["actor"] == "T01"
    detail = json.loads(audit[0]["detail"])
    assert detail["roll"] == "DEMO0502" and detail["old"] is None and detail["new"] == "absent"


def test_only_the_same_teacher_can_confirm_and_only_once(db):
    out = call(db, T01, "mark_attendance", roll="DEMO0502", subject="DBMS", status="absent")
    assert confirm(db, T03, out["pending"])[0] is False
    assert confirm(db, STUDENT, out["pending"])[0] is False
    assert confirm(db, T01, out["pending"])[0] is True
    assert confirm(db, T01, out["pending"])[0] is False


def test_cancelled_action_cannot_be_confirmed(db):
    out = call(db, T01, "mark_attendance", roll="DEMO0502", subject="DBMS", status="absent")
    assert cancel(db, T01, out["pending"]) is True
    assert confirm(db, T01, out["pending"])[0] is False
    assert status(db, "DEMO0502", "DBMS", TODAY) is None


def test_database_errors_are_generic(db):
    out = call(db, T01, "get_class_attendance", section=None, subject=["x"])
    assert out == {"error": "bad arguments"} or "database" not in json.dumps(out).lower()
