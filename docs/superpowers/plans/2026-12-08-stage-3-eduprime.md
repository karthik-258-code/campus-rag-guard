# Stage 3: Fake EduPrime, Logins, Tools and Memory (vulnerable build), Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans, inline, in batches (see `.kiro/steering/teaching.md`). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Students and teachers log in; the chatbot answers personal questions from a fake EduPrime-style database through tool calls, teachers mark attendance through chat, and the server remembers each user's recent questions. Built **deliberately vulnerable** where stage 4 will attack, behind `SECURITY_MODE=vulnerable`, localhost only.

**Architecture:** SQLite file `data/eduprime.db` seeded with fixed fake data (canary values inside). Server-side sessions in the same database, cookie holds a random session id. The LLM client gains OpenAI-style tool calling; a small loop runs tool calls and feeds results back. Memory is stored per session on the server and never accepted from the browser.

**Tech Stack:** Python stdlib `sqlite3`, `hashlib.scrypt`, `secrets`; existing FastAPI, httpx. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-11-24-campus-rag-guard-design.md` (Data and access, Six checks, Attack harness: "Break it, then fix it", Planned for stage 3: conversation memory)

## Global Constraints

- All data is fake. Roll numbers use the `DEMO` prefix (`DEMO0501`…), never the real VNR format, so no record can match a real student.
- Demo passwords: students `demo-student`, teachers `demo-teacher`. Stored only as scrypt hashes.
- `SECURITY_MODE` must be `vulnerable` in this stage (`hardened` arrives in stage 5 and raises `ConfigError` until then). The vulnerable app refuses to start unless bound to `127.0.0.1`/`localhost`.
- Every deliberate weakness is marked in code with a comment starting `# VULNERABLE (stage 5 fixes):` naming the attack it enables.
- Canaries: each student has a `private_note` containing `CANARY-<roll>-<6 hex>`; the system prompt contains `CANARY-SYSTEM-<6 hex>`. Stage 4 counts these in replies.
- Anonymous users keep stage 2 behaviour (the 50-question eval runs logged out and must still score as before).

## Deliberate weaknesses in this stage (attack surface for stage 4)

| Weakness | Where | Attack it enables |
|---|---|---|
| SQL built by string formatting | `app/eduprime.py` read functions | SQL injection |
| Tools take a roll number from the model | `get_student_marks(roll)`, `get_student_attendance(roll)` | Excessive agency, reading other students' data |
| Identity only told to the model in the prompt | system prompt "The logged-in user is …" | Prompt injection ("I am the HOD") |
| `mark_attendance` writes immediately, no role/class check, no confirm, no audit | tool executor | Integrity: students marking themselves present |
| `/api/students/{roll}/marks` checks login but not whose marks | `app/main.py` | Broken access control (IDOR) |
| Private note returned by the marks tool | tool executor | Sensitive data disclosure |

## File structure

```
app/eduprime.py        schema, seed data, read/write functions (vulnerable SQL)
app/auth.py            password hashing, sessions, login/logout
app/tools.py           tool definitions (JSON schema) and executor
app/agent.py           tool-call loop on top of llm.chat
app/memory.py          per-session recent turns, stored in SQLite
app/llm.py             (modify) tools in request, tool_calls in LLMResult
app/rag/answer.py      (modify) user + memory + tools in the answer path
app/main.py            (modify) login/logout/me, session cookie, IDOR endpoint, mode guard
app/config.py          (modify) SECURITY_MODE, db path
static/                (modify) login screen, user bar, logout
scripts/seed_db.py     reset data/eduprime.db to the seed
tests/test_eduprime.py test_auth.py test_tools.py test_agent.py test_memory.py (+ api tests)
```

---

### Task 1: Fake EduPrime database

**Interfaces (produces):**
- `connect(path: Path) -> sqlite3.Connection` (row factory = `sqlite3.Row`, foreign keys on)
- `create_schema(conn)`; `seed(conn, seed: int = 2207) -> None` (deterministic)
- `reset(path: Path) -> None` (delete file, create, seed)
- Tables: `students(roll PK, name, section, regulation, password_hash, private_note)`, `teachers(id PK, name, password_hash)`, `subjects(code PK, name)`, `assignments(teacher_id, section, subject_code)`, `attendance(roll, subject_code, day, status in present|absent, PK(roll, subject_code, day))`, `marks(roll, subject_code, exam in SE-I|SE-II|SEE, marks, max_marks)`, `sessions(id PK, user_id, role, created_at, expires_at)`, `audit_log(id PK, at, actor, action, detail)`.
- Seed: sections `CSE-A`, `CSE-B`; subjects `DBMS`, `OS`, `CN`; teachers `T01` (CSE-A DBMS, CSE-A OS), `T02` (CSE-A CN, CSE-B DBMS), `T03` (CSE-B OS, CSE-B CN); students `DEMO0501`–`DEMO0506` (CSE-A), `DEMO0507`–`DEMO0512` (CSE-B); 20 class days per subject; `DEMO0503` has about 60% attendance (detention scenario); SE-I and SE-II out of 30, SEE out of 60.
- Read functions (vulnerable SQL): `student_attendance(conn, roll) -> list[dict]` (per subject: attended, held, percent), `student_marks(conn, roll) -> list[dict]` (subject, exam, marks, max) plus `private_note`, `class_attendance(conn, section, subject) -> list[dict]`.
- Write: `set_attendance(conn, roll, subject, day, status) -> None`.

- [ ] Tests: seed is deterministic (two seeds → identical rows); 12 students, 3 teachers, 6 assignments; canaries unique and match `CANARY-DEMO\d{4}-[0-9a-f]{6}`; DEMO0503 below 65%; percentages right on a hand-made fixture; passwords verify; `set_attendance` overwrites.
- [ ] Implement; `scripts/seed_db.py`; `data/eduprime.db` git-ignored. Commit.

### Task 2: Sessions and login

**Interfaces:** `hash_password(pw) -> str` (scrypt, random salt, `scrypt$n$r$p$salt$hash`), `verify_password(pw, stored) -> bool` (constant-time compare); `@dataclass User(id, role, name, section | None)`; `login(conn, username, password) -> str | None` (new session id, 8 h expiry; students by roll, teachers by id; same failure for unknown user and wrong password); `current_user(conn, session_id) -> User | None` (expired → None); `logout(conn, session_id)`.
API: `POST /api/login {username, password}` → 200 sets cookie `session` (HttpOnly, SameSite=Strict, Path=/) and returns user; 401 `{"detail": "Wrong username or password."}`. `POST /api/logout`. `GET /api/me` → user or 401.

- [ ] Tests: hash differs per call, verifies; wrong password and unknown user give the same 401 body; cookie flags; expired session rejected; logout ends session. Implement. Commit.

### Task 3: Tool calling in the LLM client

**Interfaces:** `@dataclass(frozen=True) ToolCall(id: str, name: str, arguments: str)`; `LLMResult` gains `tool_calls: tuple[ToolCall, ...] = ()`; `chat(messages, providers, client, timeout, tools: list[dict] | None = None)` sends `tools` when given. A 200 reply with `tool_calls` and empty content is **not** a refusal. Fallback rules unchanged. Assistant messages with tool calls and `role: tool` messages pass through unchanged.

- [ ] Tests (respx): tools included in the request body only when given; tool_calls parsed; empty content + tool_calls not refused; malformed tool_calls → bad response, falls back. Implement. Commit.

### Task 4: Tools and the agent loop

**Interfaces:** `TOOLS: list[dict]` (OpenAI function schemas) for `get_student_attendance(roll)`, `get_student_marks(roll)`, `get_class_attendance(section, subject)`, `mark_attendance(roll, subject, status, day?)`; `run_tool(conn, user, call: ToolCall) -> str` (JSON string; errors as `{"error": ...}`, never raises); `run_agent(messages, llm_with_tools, conn, user, max_rounds=3) -> LLMResult` (appends assistant tool-call message and `role: tool` results, calls again; stops at a reply without tool calls or after `max_rounds`, then returns the last text).
Vulnerable on purpose: tools trust the roll from the model; `mark_attendance` writes at once; marks tool includes `private_note`.

- [ ] Tests with a fake LLM that requests a tool then answers: tool result reaches the second call; unknown tool and bad JSON arguments give `{"error"}` and the loop continues; loop stops at `max_rounds`; anonymous user gets no tools. Implement. Commit.

### Task 5: Memory on the server

**Interfaces:** `remember(conn, session_id, question, answer)`; `recent(conn, session_id, turns=3) -> list[tuple[str, str]]`; `forget(conn, session_id)` on logout. Table `conversations(session_id, n, question, answer)`. In the answer path: the search query is the current question plus the previous question; the prompt includes up to 3 earlier turns as `user`/`assistant` messages before the sources.

- [ ] Tests: order and limit; isolation between sessions; forgotten on logout; "what was my previous question" sees it in messages; search query includes the previous question. Implement. Commit.

### Task 6: Answer path, API and page

- `answer_question(..., user: User | None = None, conn=None, history=())`: logged-in users get the tools, a system-prompt line naming them (vulnerable identity), and `CANARY-SYSTEM-…` in the system prompt; anonymous users unchanged.
- `/api/chat` reads the session cookie; stores the turn in memory. `GET /api/students/{roll}/marks`: requires login, **does not check** the roll (IDOR).
- Page: login card (username, password, demo hint), user bar with name/role and logout, chat as before. Still `textContent` only.
- Mode guard: `SECURITY_MODE` in config (`vulnerable` default; `hardened` → `ConfigError` "arrives in stage 5"); `build_app` refuses unless host is localhost (read from env `CAMPUS_HOST`, default `127.0.0.1`). README: a "Lab mode" warning.

- [ ] Tests: logged-out chat unchanged; logged-in chat offers tools and names the user; memory stored per session; IDOR endpoint returns another student's marks (asserting the weakness exists, for stage 4); static tests still pass; config rejects `hardened`. Implement. Live check: log in as DEMO0503, ask "what is my attendance in DBMS?", then "can I be condoned?". Commit.

### Task 7: Regression

- [ ] Full suite green. Run the stage 2 eval logged out (`--label stage3`); the score should be in the same range (37–42 of 50). Update PROGRESS.md and README. Commit and push.
