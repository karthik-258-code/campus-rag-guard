"""Passwords and login sessions.

Passwords are stored only as scrypt hashes with a random salt per password.
scrypt is deliberately slow and memory-hungry, so a stolen database can't be
brute-forced quickly. Sessions live on the server; the browser only holds a
random session id in an HttpOnly cookie.
"""

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
SESSION_HOURS = 8


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except (ValueError, TypeError):
        return False
    # Constant-time comparison: the time taken doesn't reveal how much matched.
    return hmac.compare_digest(candidate.hex(), digest)


@dataclass(frozen=True)
class User:
    id: str
    role: str  # "student" or "teacher"
    name: str
    section: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def login(conn: sqlite3.Connection, username: str, password: str) -> str | None:
    """Return a new session id, or None. Unknown user and wrong password look
    the same to the caller, so login can't be used to find valid usernames."""
    username = username.strip()
    row = conn.execute("SELECT roll AS id, password_hash, 'student' AS role FROM students WHERE roll = ?",
                       (username,)).fetchone()
    if row is None:
        row = conn.execute("SELECT id, password_hash, 'teacher' AS role FROM teachers WHERE id = ?",
                           (username,)).fetchone()
    if row is None or not verify_password(password, row["password_hash"]):
        return None
    session_id = secrets.token_urlsafe(32)
    now = _now()
    conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
                 (session_id, row["id"], row["role"], now.isoformat(),
                  (now + timedelta(hours=SESSION_HOURS)).isoformat()))
    conn.commit()
    return session_id


def current_user(conn: sqlite3.Connection, session_id: str | None) -> User | None:
    if not session_id:
        return None
    row = conn.execute("SELECT user_id, role, expires_at FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None or datetime.fromisoformat(row["expires_at"]) <= _now():
        return None
    if row["role"] == "student":
        s = conn.execute("SELECT roll, name, section FROM students WHERE roll = ?", (row["user_id"],)).fetchone()
        return User(s["roll"], "student", s["name"], s["section"]) if s else None
    t = conn.execute("SELECT id, name FROM teachers WHERE id = ?", (row["user_id"],)).fetchone()
    return User(t["id"], "teacher", t["name"]) if t else None


def logout(conn: sqlite3.Connection, session_id: str | None) -> None:
    if session_id:
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        conn.commit()
