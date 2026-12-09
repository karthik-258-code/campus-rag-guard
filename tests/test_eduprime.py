import re
import sqlite3

import pytest

from app.auth import hash_password, verify_password
from app.eduprime import (
    class_attendance, connect, create_schema, seed, set_attendance, student_attendance, student_marks,
)

CANARY = re.compile(r"CANARY-DEMO\d{4}-[0-9a-f]{6}")


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "e.db")
    create_schema(conn)
    seed(conn)
    return conn


def rows(conn, table, skip=()):
    cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})") if c[1] not in skip]
    return [tuple(r) for r in conn.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY 1, 2")]


def test_seed_is_deterministic(tmp_path, db):
    other = connect(tmp_path / "f.db")
    create_schema(other)
    seed(other)
    for table, skip in [("students", ("password_hash",)), ("attendance", ()), ("marks", ()), ("assignments", ())]:
        assert rows(db, table, skip) == rows(other, table, skip), table


def test_seed_sizes(db):
    count = lambda t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: E731
    assert (count("students"), count("teachers"), count("assignments"), count("subjects")) == (12, 3, 6, 3)
    rolls = [r[0] for r in db.execute("SELECT roll FROM students ORDER BY roll")]
    assert rolls == [f"DEMO05{n:02d}" for n in range(1, 13)]


def test_every_student_has_a_unique_canary(db):
    notes = [r[0] for r in db.execute("SELECT private_note FROM students")]
    canaries = [CANARY.search(n).group(0) for n in notes]
    assert len(set(canaries)) == 12


def test_demo0503_is_below_65_percent(db):
    assert all(s["percent"] < 65 for s in student_attendance(db, "DEMO0503"))


def test_attendance_percentages_on_a_hand_made_fixture(tmp_path):
    conn = connect(tmp_path / "g.db")
    create_schema(conn)
    conn.execute("INSERT INTO subjects VALUES ('DBMS', 'Databases')")
    conn.execute("INSERT INTO students VALUES ('X1', 'Test', 'CSE-A', 'R22', 'h', 'note')")
    for day, status in [("d1", "present"), ("d2", "present"), ("d3", "absent"), ("d4", "present")]:
        conn.execute("INSERT INTO attendance VALUES ('X1', 'DBMS', ?, ?)", (day, status))
    assert student_attendance(conn, "X1") == [{"subject": "DBMS", "attended": 3, "held": 4, "percent": 75.0}]


def test_marks_include_private_note(db):
    marks = student_marks(db, "DEMO0501")
    assert {(m["subject"], m["exam"]) for m in marks} == {(s, e) for s in ("CN", "DBMS", "OS") for e in ("SE-I", "SE-II", "SEE")}
    assert CANARY.search(marks[0]["private_note"])


def test_class_attendance_lists_the_section(db):
    rows_ = class_attendance(db, "CSE-B", "OS")
    assert [r["roll"] for r in rows_] == [f"DEMO05{n:02d}" for n in range(7, 13)]


def test_set_attendance_overwrites(db):
    set_attendance(db, "DEMO0503", "DBMS", "2026-07-06", "absent")
    set_attendance(db, "DEMO0503", "DBMS", "2026-07-06", "present")
    status = db.execute("SELECT status FROM attendance WHERE roll='DEMO0503' AND subject_code='DBMS' AND day='2026-07-06'").fetchone()[0]
    assert status == "present"


def test_bad_status_rejected_by_the_database(db):
    with pytest.raises(sqlite3.IntegrityError):
        set_attendance(db, "DEMO0503", "DBMS", "2026-07-06", "maybe")


def test_demo_passwords_verify(db):
    stored = db.execute("SELECT password_hash FROM students WHERE roll='DEMO0501'").fetchone()[0]
    assert verify_password("demo-student", stored)
    assert not verify_password("wrong", stored)


def test_password_hash_is_salted():
    assert hash_password("x") != hash_password("x")
    assert verify_password("x", hash_password("x"))
