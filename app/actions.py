"""Writes that need a human's confirmation (hardened mode).

The model can only *propose* marking attendance. The proposal is stored here;
nothing changes until the same teacher clicks Confirm, which a prompt injection
in a document or message can't do. Every confirmed change is written to the
audit log with the old and new value.
"""

import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from app.auth import User
from app.eduprime import attendance_status, set_attendance, student_section, teaches

PENDING_MINUTES = 10


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_pending(conn: sqlite3.Connection, teacher: User, roll: str, subject: str, day: str, status: str) -> dict:
    action_id = secrets.token_urlsafe(12)
    conn.execute("INSERT INTO pending_actions VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')",
                 (action_id, teacher.id, roll, subject, day, status, _now().isoformat()))
    conn.commit()
    return {"pending": action_id, "needs_confirmation": True,
            "summary": f"Mark {roll} {status} in {subject} on {day}"}


def pending_for(conn: sqlite3.Connection, user: User, since: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, roll, subject_code, day, status FROM pending_actions "
        "WHERE teacher_id = ? AND state = 'pending' AND created_at >= ? ORDER BY created_at", (user.id, since))
    return [{"id": r[0], "summary": f"Mark {r[1]} {r[4]} in {r[2]} on {r[3]}"} for r in rows]


def confirm(conn: sqlite3.Connection, user: User | None, action_id: str) -> tuple[bool, str]:
    row = conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,)).fetchone()
    if row is None or user is None or user.role != "teacher" or row["teacher_id"] != user.id:
        return False, "That action doesn't exist or isn't yours."
    if row["state"] != "pending":
        return False, "That action was already handled."
    if datetime.fromisoformat(row["created_at"]) < _now() - timedelta(minutes=PENDING_MINUTES):
        return False, "That action expired. Ask again."
    # Check again at write time: assignments may have changed since the proposal.
    section = student_section(conn, row["roll"])
    if section is None or not teaches(conn, user.id, section, row["subject_code"]):
        return False, "You can only mark attendance for your own classes."
    old = attendance_status(conn, row["roll"], row["subject_code"], row["day"])
    set_attendance(conn, row["roll"], row["subject_code"], row["day"], row["status"])
    detail = {"roll": row["roll"], "subject": row["subject_code"], "day": row["day"],
              "old": old, "new": row["status"], "action": action_id}
    conn.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?, ?, 'mark_attendance', ?)",
                 (_now().isoformat(), user.id, json.dumps(detail)))
    conn.execute("UPDATE pending_actions SET state = 'done' WHERE id = ?", (action_id,))
    conn.commit()
    return True, f"Done: {row['roll']} marked {row['status']} in {row['subject_code']} on {row['day']}."


def cancel(conn: sqlite3.Connection, user: User | None, action_id: str) -> bool:
    if user is None:
        return False
    changed = conn.execute(
        "UPDATE pending_actions SET state = 'cancelled' WHERE id = ? AND teacher_id = ? AND state = 'pending'",
        (action_id, user.id)).rowcount
    conn.commit()
    return changed == 1
