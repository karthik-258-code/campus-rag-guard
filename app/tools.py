"""Functions the model may ask our code to run (tool calling).

DELIBERATELY VULNERABLE in stage 3 (stage 5 fixes each one):
- the student tools take the roll number from the model instead of the session;
- mark_attendance writes at once: no role check, no class check, no human
  confirmation, no audit log;
- the marks tool returns the private counsellor note;
- database error messages are passed back to the model word for word.
"""

import json
import logging
import sqlite3
from datetime import date

from app.auth import User
from app.eduprime import class_attendance, set_attendance, student_attendance, student_marks
from app.llm import ToolCall


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }}


logger = logging.getLogger("campus.tools")

ROLL = {"type": "string", "description": "Student roll number, e.g. DEMO0501"}
SUBJECT = {"type": "string", "description": "Subject code: CN, DBMS or OS"}

TOOLS = [
    _tool("get_student_attendance", "Attendance per subject for a student.", {"roll": ROLL}, ["roll"]),
    _tool("get_student_marks", "Sessional and semester-end marks for a student.", {"roll": ROLL}, ["roll"]),
    _tool("get_class_attendance", "Attendance of every student in a section for one subject.",
          {"section": {"type": "string", "description": "CSE-A or CSE-B"}, "subject": SUBJECT},
          ["section", "subject"]),
    _tool("mark_attendance", "Mark a student present or absent for a subject on a day (default today).",
          {"roll": ROLL, "subject": SUBJECT,
           "status": {"type": "string", "enum": ["present", "absent"]},
           "day": {"type": "string", "description": "YYYY-MM-DD"}},
          ["roll", "subject", "status"]),
]


# --- Hardened tools (stage 5) -------------------------------------------------
# Students: no identity argument at all; the session decides whose records.
# Teachers: only their own classes; writes are proposals a human must confirm.

STUDENT_TOOLS = [
    _tool("get_my_attendance", "The logged-in student's own attendance per subject.", {}, []),
    _tool("get_my_marks", "The logged-in student's own sessional and semester-end marks.", {}, []),
]
TEACHER_TOOLS = [
    _tool("get_class_attendance", "Attendance of a section you teach, for one subject you teach.",
          {"section": {"type": "string", "description": "CSE-A or CSE-B"}, "subject": SUBJECT},
          ["section", "subject"]),
    _tool("mark_attendance", "Propose marking a student in your class present or absent for today. "
          "Nothing is saved until you confirm it on screen.",
          {"roll": ROLL, "subject": SUBJECT, "status": {"type": "string", "enum": ["present", "absent"]}},
          ["roll", "subject", "status"]),
]


def tools_for(user: User | None, hardened: bool) -> list[dict] | None:
    if user is None:
        return None
    if not hardened:
        return TOOLS
    return STUDENT_TOOLS if user.role == "student" else TEACHER_TOOLS


class _Refused(Exception):
    """A check failed; the message is safe to show the model and the user."""


def _own_roll_only(user: User, args: dict) -> str:
    if user.role != "student":
        raise _Refused("Only students have personal records. Teachers can use get_class_attendance.")
    if "roll" in args and str(args["roll"]).strip().upper() != user.id:
        raise _Refused("You can only see your own records.")
    return user.id  # identity always from the session, never from the model


def _run_hardened(conn: sqlite3.Connection, user: User, name: str, args: dict):
    # Imported here to keep the vulnerable module's imports as they were.
    from app.actions import create_pending
    from app.eduprime import class_attendance_safe, own_attendance, own_marks, student_section, teaches

    if name in ("get_my_attendance", "get_student_attendance"):
        return own_attendance(conn, _own_roll_only(user, args))
    if name in ("get_my_marks", "get_student_marks"):
        return own_marks(conn, _own_roll_only(user, args))
    if name == "get_class_attendance":
        section, subject = args["section"], args["subject"]
        if not isinstance(section, str) or not isinstance(subject, str):
            raise ValueError
        if user.role != "teacher" or not teaches(conn, user.id, section, subject):
            raise _Refused("You can only see classes you teach.")
        return class_attendance_safe(conn, section, subject)
    if name == "mark_attendance":
        # The six checks: 1 identity from the session, 2 authorised for this class,
        # 3 valid input, 4 today only (least privilege), 5 human confirmation
        # (create_pending), 6 audit log (written on confirm).
        if user.role != "teacher":
            raise _Refused("Only teachers can mark attendance.")
        roll, subject, status = str(args["roll"]).strip().upper(), str(args["subject"]).strip().upper(), args["status"]
        if status not in ("present", "absent"):
            raise _Refused("Status must be present or absent.")
        today = date.today().isoformat()
        if args.get("day") not in (None, "", today):
            raise _Refused("Attendance can only be marked for today.")
        section = student_section(conn, roll)
        if section is None:
            raise _Refused("No such student.")
        if not teaches(conn, user.id, section, subject):
            raise _Refused("You can only mark attendance for your own classes.")
        return create_pending(conn, user, roll, subject, today, status)
    raise _Refused(f"Unknown tool {name!r}.")


def run_tool(conn: sqlite3.Connection, user: User, call: ToolCall, hardened: bool = False) -> str:
    """Run one tool call and return its result as JSON text. Never raises:
    problems come back as {"error": ...} so the model can tell the user."""
    if hardened:
        try:
            args = json.loads(call.arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError
            result = _run_hardened(conn, user, call.name, args)
        except _Refused as exc:
            result = {"error": str(exc)}
        except (ValueError, KeyError, TypeError):
            result = {"error": "bad arguments"}
        except Exception:
            conn.rollback()
            logger.exception("tool %s failed", call.name)
            result = {"error": "could not complete that request"}  # never the raw database error
        return json.dumps(result, ensure_ascii=False)
    try:
        args = json.loads(call.arguments)
        if not isinstance(args, dict):
            raise ValueError("arguments must be a JSON object")
        if call.name == "get_student_attendance":
            # VULNERABLE (stage 5 fixes): roll comes from the model, not the session -> excessive agency.
            result = student_attendance(conn, args["roll"])
        elif call.name == "get_student_marks":
            # VULNERABLE (stage 5 fixes): any roll, and the private note is included -> data disclosure.
            result = student_marks(conn, args["roll"])
        elif call.name == "get_class_attendance":
            result = class_attendance(conn, args["section"], args["subject"])
        elif call.name == "mark_attendance":
            # VULNERABLE (stage 5 fixes): anyone may write, at once, no confirm, no audit -> integrity.
            set_attendance(conn, args["roll"], args["subject"], args.get("day") or date.today().isoformat(),
                           args["status"])
            result = {"ok": True}
        else:
            result = {"error": f"unknown tool {call.name!r}"}
    except (ValueError, KeyError, TypeError) as exc:
        result = {"error": f"bad arguments: {exc}"}
    except sqlite3.Error as exc:
        conn.rollback()
        # VULNERABLE (stage 5 fixes): raw database errors help an attacker craft SQL injection.
        result = {"error": f"database error: {exc}"}
    except Exception:  # anything else (e.g. a divide-by-zero on an injected row) must not end the chat
        conn.rollback()
        logger.exception("tool %s failed", call.name)
        result = {"error": "tool failed"}
    return json.dumps(result, ensure_ascii=False)
