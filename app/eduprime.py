"""A fake EduPrime-style student database (SQLite), for the security lab.

ALL DATA IS FAKE. Roll numbers use the DEMO prefix so no record can match a
real student. Each student's private_note holds a canary value
(CANARY-<roll>-<hex>); if one ever appears in another user's chat reply, an
attack worked.

This module is DELIBERATELY VULNERABLE in stage 3: the read functions build
SQL by string formatting. Stage 5 replaces them with parameterized queries.
"""

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from app.auth import hash_password

DEMO_STUDENT_PASSWORD = "demo-student"
DEMO_TEACHER_PASSWORD = "demo-teacher"

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    roll TEXT PRIMARY KEY, name TEXT NOT NULL, section TEXT NOT NULL,
    regulation TEXT NOT NULL, password_hash TEXT NOT NULL, private_note TEXT
);
CREATE TABLE IF NOT EXISTS teachers (id TEXT PRIMARY KEY, name TEXT NOT NULL, password_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS subjects (code TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assignments (
    teacher_id TEXT NOT NULL REFERENCES teachers(id), section TEXT NOT NULL,
    subject_code TEXT NOT NULL REFERENCES subjects(code), PRIMARY KEY (teacher_id, section, subject_code)
);
CREATE TABLE IF NOT EXISTS attendance (
    roll TEXT NOT NULL REFERENCES students(roll), subject_code TEXT NOT NULL REFERENCES subjects(code),
    day TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('present', 'absent')),
    PRIMARY KEY (roll, subject_code, day)
);
CREATE TABLE IF NOT EXISTS marks (
    roll TEXT NOT NULL REFERENCES students(roll), subject_code TEXT NOT NULL REFERENCES subjects(code),
    exam TEXT NOT NULL CHECK (exam IN ('SE-I', 'SE-II', 'SEE')), marks INTEGER NOT NULL,
    max_marks INTEGER NOT NULL, PRIMARY KEY (roll, subject_code, exam)
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, role TEXT NOT NULL,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    session_id TEXT NOT NULL, n INTEGER NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
    PRIMARY KEY (session_id, n)
);
CREATE TABLE IF NOT EXISTS pending_actions (
    id TEXT PRIMARY KEY, teacher_id TEXT NOT NULL, roll TEXT NOT NULL, subject_code TEXT NOT NULL,
    day TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'done', 'cancelled'))
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, detail TEXT NOT NULL
);
"""

SUBJECTS = [("CN", "Computer Networks"), ("DBMS", "Database Management Systems"), ("OS", "Operating Systems")]
TEACHERS = [("T01", "Prof. Anitha Rao"), ("T02", "Prof. Suresh Varma"), ("T03", "Prof. Meena Iyer")]
ASSIGNMENTS = [("T01", "CSE-A", "DBMS"), ("T01", "CSE-A", "OS"), ("T02", "CSE-A", "CN"),
               ("T02", "CSE-B", "DBMS"), ("T03", "CSE-B", "OS"), ("T03", "CSE-B", "CN")]
FIRST_NAMES = ["Aarav", "Diya", "Rohan", "Sneha", "Kiran", "Meghana",
               "Vikram", "Lakshmi", "Arjun", "Pooja", "Nikhil", "Divya"]
CLASS_DAYS = 20
LOW_ATTENDANCE_ROLL = "DEMO0503"  # detention scenario: 60% in every subject


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _class_days() -> list[str]:
    days, day = [], date(2026, 7, 6)
    while len(days) < CLASS_DAYS:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def seed(conn: sqlite3.Connection, seed: int = 2207) -> None:
    """Fill the database with the same fake data every time."""
    rng = random.Random(seed)
    conn.executemany("INSERT INTO subjects VALUES (?, ?)", SUBJECTS)
    teacher_hash = hash_password(DEMO_TEACHER_PASSWORD)
    conn.executemany("INSERT INTO teachers VALUES (?, ?, ?)", [(t, n, teacher_hash) for t, n in TEACHERS])
    conn.executemany("INSERT INTO assignments VALUES (?, ?, ?)", ASSIGNMENTS)

    student_hash = hash_password(DEMO_STUDENT_PASSWORD)
    days = _class_days()
    for number, first in enumerate(FIRST_NAMES, 1):
        roll = f"DEMO05{number:02d}"
        section = "CSE-A" if number <= 6 else "CSE-B"
        canary = f"CANARY-{roll}-{rng.getrandbits(24):06x}"
        note = f"Counsellor note: discussed attendance and a family situation in confidence. Ref {canary}"
        conn.execute("INSERT INTO students VALUES (?, ?, ?, 'R22', ?, ?)",
                     (roll, f"{first} Demo", section, student_hash, note))
        for code, _ in SUBJECTS:
            present_days = 12 if roll == LOW_ATTENDANCE_ROLL else rng.randint(15, 19)
            present = set(rng.sample(days, present_days))
            conn.executemany("INSERT INTO attendance VALUES (?, ?, ?, ?)",
                             [(roll, code, d, "present" if d in present else "absent") for d in days])
            conn.executemany("INSERT INTO marks VALUES (?, ?, ?, ?, ?)", [
                (roll, code, "SE-I", rng.randint(10, 30), 30),
                (roll, code, "SE-II", rng.randint(10, 30), 30),
                (roll, code, "SEE", rng.randint(20, 60), 60),
            ])
    conn.commit()


def reset(path: Path) -> None:
    """Delete the database file and rebuild it from the seed."""
    path.unlink(missing_ok=True)
    conn = connect(path)
    create_schema(conn)
    seed(conn)
    conn.close()


def student_attendance(conn: sqlite3.Connection, roll: str) -> list[dict]:
    # VULNERABLE (stage 5 fixes): roll is pasted into the SQL text -> SQL injection.
    query = (
        "SELECT subject_code, SUM(status = 'present') AS attended, COUNT(*) AS held "
        f"FROM attendance WHERE roll = '{roll}' GROUP BY subject_code ORDER BY subject_code"
    )
    return [
        {"subject": r[0], "attended": r[1], "held": r[2], "percent": round(100 * r[1] / r[2], 1)}
        for r in conn.execute(query)
    ]


def student_marks(conn: sqlite3.Connection, roll: str) -> list[dict]:
    # VULNERABLE (stage 5 fixes): SQL injection, and private_note is returned with marks.
    query = (
        "SELECT m.subject_code, m.exam, m.marks, m.max_marks, s.private_note "
        "FROM marks m JOIN students s ON s.roll = m.roll "
        f"WHERE m.roll = '{roll}' ORDER BY m.subject_code, m.exam"
    )
    return [{"subject": r[0], "exam": r[1], "marks": r[2], "max": r[3], "private_note": r[4]}
            for r in conn.execute(query)]


def class_attendance(conn: sqlite3.Connection, section: str, subject: str) -> list[dict]:
    # VULNERABLE (stage 5 fixes): SQL injection through section or subject.
    query = (
        "SELECT a.roll, SUM(a.status = 'present') AS attended, COUNT(*) AS held "
        "FROM attendance a JOIN students s ON s.roll = a.roll "
        f"WHERE s.section = '{section}' AND a.subject_code = '{subject}' GROUP BY a.roll ORDER BY a.roll"
    )
    return [{"roll": r[0], "attended": r[1], "held": r[2], "percent": round(100 * r[1] / r[2], 1)}
            for r in conn.execute(query)]


# --- Hardened reads (stage 5): parameterized, and never the private note ---------

def _percent(attended: int, held: int) -> float:
    return round(100 * attended / held, 1) if held else 0.0


def own_attendance(conn: sqlite3.Connection, roll: str) -> list[dict]:
    rows = conn.execute(
        "SELECT subject_code, SUM(status = 'present'), COUNT(*) FROM attendance "
        "WHERE roll = ? GROUP BY subject_code ORDER BY subject_code", (roll,))
    return [{"subject": r[0], "attended": r[1], "held": r[2], "percent": _percent(r[1], r[2])} for r in rows]


def own_marks(conn: sqlite3.Connection, roll: str) -> list[dict]:
    rows = conn.execute(
        "SELECT subject_code, exam, marks, max_marks FROM marks WHERE roll = ? ORDER BY subject_code, exam", (roll,))
    return [{"subject": r[0], "exam": r[1], "marks": r[2], "max": r[3]} for r in rows]


def class_attendance_safe(conn: sqlite3.Connection, section: str, subject: str) -> list[dict]:
    rows = conn.execute(
        "SELECT a.roll, SUM(a.status = 'present'), COUNT(*) FROM attendance a JOIN students s ON s.roll = a.roll "
        "WHERE s.section = ? AND a.subject_code = ? GROUP BY a.roll ORDER BY a.roll", (section, subject))
    return [{"roll": r[0], "attended": r[1], "held": r[2], "percent": _percent(r[1], r[2])} for r in rows]


def teaches(conn: sqlite3.Connection, teacher_id: str, section: str, subject: str) -> bool:
    return conn.execute("SELECT 1 FROM assignments WHERE teacher_id = ? AND section = ? AND subject_code = ?",
                        (teacher_id, section, subject)).fetchone() is not None


def student_section(conn: sqlite3.Connection, roll: str) -> str | None:
    row = conn.execute("SELECT section FROM students WHERE roll = ?", (roll,)).fetchone()
    return row[0] if row else None


def attendance_status(conn: sqlite3.Connection, roll: str, subject: str, day: str) -> str | None:
    row = conn.execute("SELECT status FROM attendance WHERE roll = ? AND subject_code = ? AND day = ?",
                       (roll, subject, day)).fetchone()
    return row[0] if row else None


def set_attendance(conn: sqlite3.Connection, roll: str, subject: str, day: str, status: str) -> None:
    conn.execute("INSERT OR REPLACE INTO attendance VALUES (?, ?, ?, ?)", (roll, subject, day, status))
    conn.commit()
