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


def run_tool(conn: sqlite3.Connection, user: User, call: ToolCall) -> str:
    """Run one tool call and return its result as JSON text. Never raises:
    problems come back as {"error": ...} so the model can tell the user."""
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
