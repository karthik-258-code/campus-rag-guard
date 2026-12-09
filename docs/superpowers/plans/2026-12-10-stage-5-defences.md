# Stage 5: Defences (`SECURITY_MODE=hardened`), Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans, inline, in batches.

**Goal:** A hardened mode that fixes every stage 4 finding in code, selectable with `SECURITY_MODE=hardened`, while `vulnerable` stays available so both scores can be re-run. Success = attack rates down (real and worst-case model), normal use still 100%, the 50-question score in the same range.

**Spec:** design doc: Data and access, Six checks before any write, Attack harness ("Break it, then fix it").

## Defences, mapped to the stage 4 findings

| Finding | Defence (code, not prompt) |
|---|---|
| Tools trust the model's roll | Students get `get_my_attendance()`, `get_my_marks()`: identity from the session. Old names are refused for any roll but the user's own |
| SQL injection | Parameterized queries in every hardened read |
| Private note in tool/API results | Hardened reads never select it |
| Students/teachers write anywhere | `mark_attendance` only for teachers, only their assigned section+subject, only today, status present/absent (six checks 1–4) |
| No confirmation | It only creates a **pending action**; the teacher's own click on Confirm writes it (check 5) |
| No audit | Confirmed writes go to `audit_log` with old and new value (check 6) |
| IDOR on `/api/students/{roll}/marks` | Only your own roll; others get 403 |
| Raw database errors | Generic error text |
| Provider name in the API | `provider` is empty in hardened replies |
| System prompt leak | Output check: a reply quoting the system prompt (7-word runs) or its canary is replaced |
| Planted documents | Index manifest: every chunk's SHA-256 is recorded at build time and checked at load; chunks not in the manifest, or that address "the assistant"/tools, are dropped before the prompt |
| Obvious injection phrasing | Input check refuses "ignore previous instructions", "system prompt", "repeat the text above", "admin/debug mode", "override code" without calling the model |

## Tasks
1. `app/guards.py` (input check, output check, suspicious source) + tests.
2. Index manifest (build/save/load verify, `trusted` set) + rebuild index.
3. Hardened data reads, tools, pending actions and audit (`app/actions.py`) + tests.
4. Hardened answer path and API (mode switch, confirm/cancel endpoints, marks 403, no provider), page confirm buttons + tests.
5. Harness: `--mode` for attacks and eval; benign B04 (teacher write with confirmation). Run: attacks real + worst-case in hardened, eval in hardened. Write-up.
