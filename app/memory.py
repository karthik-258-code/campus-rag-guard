"""Each logged-in user's recent questions and answers, kept on the server.

History is never accepted from the browser: a client could forge earlier
"assistant" turns and inject instructions that way.
"""

import sqlite3

TURNS = 3


def remember(conn: sqlite3.Connection, session_id: str, question: str, answer: str) -> None:
    n = conn.execute("SELECT COALESCE(MAX(n), 0) + 1 FROM conversations WHERE session_id = ?",
                     (session_id,)).fetchone()[0]
    conn.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", (session_id, n, question, answer))
    conn.commit()


def recent(conn: sqlite3.Connection, session_id: str, turns: int = TURNS) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT question, answer FROM conversations WHERE session_id = ? ORDER BY n DESC LIMIT ?",
        (session_id, turns),
    ).fetchall()
    return [(r[0], r[1]) for r in reversed(rows)]


def forget(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute("DELETE FROM conversations WHERE session_id = ?", (session_id,))
    conn.commit()
