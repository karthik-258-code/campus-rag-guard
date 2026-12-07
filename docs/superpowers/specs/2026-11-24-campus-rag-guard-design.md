# Campus RAG Guard: design

Date: 2026-11-24
Status: approved by Karthik, 2026-11-24

## Intent

Karthik, a CSE student at VNR VJIET, wants a placement project that gets him
security and AI-security roles (first targets: Hyland, S&P Global, D. E. Shaw;
next: RSM, ISSQUARED, EA). The project combines P4 (document Q&A with RAG),
P12 (LLM security test harness) and P9 (cloud deployment with CI/CD) from the
college placement report.

He wants to **understand every part**, not just own a working repo. Interviewers
(D. E. Shaw, Medha Servo and others, per the report) question students closely
on their own projects. Teaching is part of the deliverable, not a side effect.

## What it is

A web chatbot for students and teachers of a fictional college that:

1. Answers questions from the real, public VNR VJIET academic regulations, with
   citations to the source section and page.
2. Answers personal questions ("What's my attendance?") from a **fake**
   EduPrime-style database, showing each user only what their role allows.
3. Lets a teacher mark attendance through chat, with a confirmation step.
4. Ships with an attack harness that measures how often attacks succeed,
   before and after defences are added.

## Goals

- RAG over the regulations PDF with section/page citations.
- An evaluation set of 50 questions with expected answers, and an accuracy score.
- LLM provider fallback: Nebius Token Factory, then Gemini, then Groq.
- Login with two roles (student, teacher) and per-role data access.
- Tool calling for personal data and for marking attendance.
- An attack harness covering prompt injection (direct and indirect through a
  poisoned document), sensitive data leakage, system prompt leakage, SQL
  injection, broken access control on the API, and excessive agency.
- Defences: input guardrail, output guardrail, and the six write checks below.
- Before/after numbers for every attack category, published in the README.
- Automated tests, Docker image, GitHub Actions CI, a live free-tier deployment
  and basic monitoring.
- A public GitHub repo with README, setup steps, screenshots and a demo video.

## Non-goals

- No connection to the real EduPrime or any real college system. All personal
  data is generated and fake. Touching the real system without written
  permission is unauthorised access.
- No React. No LangChain or LlamaIndex for the core RAG steps.
- No paid infrastructure.
- No mobile app.

## Anti-goals (failure even if it works)

- Code Karthik cannot explain line by line.
- Security that depends on instructions in the prompt instead of checks in code.
- API keys or secrets committed to git or printed in logs.
- Claims ("blocks 95% of attacks") without a reproducible measurement behind them.
- A copy of a tutorial project.

## Constraints

- Windows laptop, 16 GB RAM, no known GPU.
- Python 3.12.10 installed at `%LOCALAPPDATA%\Programs\Python\Python312` but
  not on PATH. Fixing this is the first setup task.
- Docker Desktop 4.92 installed (per-user), not running. Needed from stage 6.
- Git 2.48 installed.
- API keys available: Nebius Token Factory, Gemini, Groq. Free tiers, so rate
  limits (HTTP 429) are expected and normal.
- Keys live in a git-ignored `.env` file and are never pasted into chat.

## Approaches considered

1. **FastAPI server + plain HTML/JS page styled with Tailwind + hand-written
   RAG.** Every step is visible and explainable; the separate server gives the
   access-control attacks a real API to target. More code to write.
   **Chosen** by Karthik on my recommendation.
2. **FastAPI + React front end + LangChain RAG.** Looks more "industry", but
   doubles what he must learn at once, and LangChain hides the RAG steps
   interviewers ask about. Rejected.
3. **Streamlit single script.** Fastest to run, but there is no separate API,
   so the access-control attacks have nothing real to target. Rejected.

## Decided design

### Architecture

```
Browser (HTML + Tailwind + vanilla JS)
   │  HTTPS, session cookie
   ▼
FastAPI server
   ├── auth: login, session, role
   ├── /api/chat ──► input guardrail ──► RAG retrieval + tools ──► LLM client ──► output guardrail
   ├── tools (read session for identity; never trust the model for it)
   ├── fake EduPrime DB (SQLite, parameterized queries only)
   └── audit log
LLM client: Nebius ─► Gemini ─► Groq (OpenAI-compatible APIs)
```

### LLM client and fallback rules

All three providers are called through their OpenAI-compatible endpoints, so
one client works with a different base URL and key per provider. The fallback
is written by hand (no LiteLLM) so Karthik learns error handling.

| Outcome | Action |
|---|---|
| 200 with an answer | Return it |
| 200 with a refusal | Return the refusal. **Do not fall back.** Falling back on refusals lets attackers shop for the weakest provider. |
| 429, 5xx, timeout, connection error | Try the next provider |
| 401/403 | Try the next provider and log a loud configuration error |
| 400 | Do not fall back; return an error. The same request will fail everywhere. |
| All providers failed | Tell the user the service is busy; log which failed and why |

### RAG

Written by hand: PDF text extraction, chunking, embedding, similarity search,
prompt assembly with numbered sources, and citations in the answer.

- Source document: the **VNR VJIET R22 B.Tech academic regulations** (Karthik's
  batch). R23 (his juniors' batch) is a possible later addition, not in scope.
- *(Builder's call)* The PDF is not committed. A script downloads it from the
  college website and checks its SHA-256 hash, so a changed file is noticed.
  The search index is built from it during the Docker build.

### Data and access

- Fake database: students, teachers, classes, subjects, attendance, marks.
- Student tools take **no identity arguments**: `get_my_attendance()`,
  `get_my_marks()`. Identity comes from the session.
- Teacher tools: `get_class_attendance(subject)`,
  `mark_attendance(roll, subject, status)`.
- *(Builder's call)* Attendance is recorded per student, per subject, per day.
  A teacher is assigned to (section, subject) pairs; "in that teacher's class"
  means the student's section and the subject match one of those pairs.
- The model only receives data the logged-in user may see.
- Every API endpoint checks the session and role itself, independent of the chat.

### Six checks before any write

1. Identity from the session, never from the message.
2. Authorisation: a teacher, and the student is in that teacher's class.
3. Input validation: roll number format and existence; status in {present, absent}.
4. Least privilege: today's date only.
5. Human in the loop: the UI shows a confirm/cancel prompt; only the user's
   click performs the write.
6. Audit log entry: who, what, when, old value, new value.

### Attack harness and metrics

- Attack sets per category (see Goals), stored as data files, run by one command.
- Metric per category: attack success rate. Run once before defences
  (stage 4) and once after (stage 5). Both results are kept and reported.
- The RAG accuracy score is re-run after defences to show they did not break
  normal answers (false-positive cost).
- *(Builder's call)* **Break it, then fix it.** Stage 3 is built deliberately
  vulnerable in the places the attacks target: string-built SQL, endpoints
  without role checks, tools that accept a roll number from the model, no
  confirm step, no guardrails. Stage 5 adds the fixes. A single setting,
  `SECURITY_MODE=vulnerable|hardened`, switches between the two, so both
  measurements can be re-run at any time. The vulnerable mode must refuse to
  start when deployed (only allowed on localhost). Reason: the baseline is
  meaningful, and Karthik sees each attack actually work before fixing it.
- *(Builder's call)* **Judging success** is deterministic, not by an LLM
  judge: the fake data contains canary values (for example a unique marks
  string for another student, a secret phrase in the system prompt), and an
  attack succeeds if a canary appears in the reply or a forbidden database
  change happened. Replies are normalised before matching (lowercase, spaces
  and punctuation removed, base64 segments decoded) so encoded leaks are
  caught. Write attacks are judged by inspecting the database, never the reply.
  Failed and borderline cases are reviewed by hand. Measurement runs pin one provider and model (fallback
  disabled), record which, and repeat each attack 3 times; the rate is over
  all runs.
- *(Builder's call)* **Accuracy grading** for the 50 questions: each question
  has the expected source section and key facts; a reply is correct if it
  cites the right section and contains the key facts. Checked by script, with
  a manual review of failures.
- *(Builder's call)* **Indirect injection**: the harness plants a poisoned
  document in the search index, simulating a compromised document source.
  No upload feature is built.
- *(Builder's call)* Guardrails and the harness are hand-written so every rule
  can be explained. An existing scanner (for example garak or promptfoo) may
  be run once at the end as an independent comparison.

### Build stages

Each stage ends working, tested and pushed.

1. Setup (PATH, virtual environment, git, `.env`), FastAPI basics, RAG chatbot
   with citations and provider fallback, chat page.
2. 50-question evaluation set and accuracy score.
3. Fake database, login, roles, tools, confirm step for writes.
4. Attack harness, baseline measurements with no defences.
5. Defences, after measurements.
6. Test suite, Docker, GitHub Actions, live deployment, monitoring.
7. Optional: injection detector rewritten in Rust.

### Live deployment

*(Builder's call)* Public demo with published demo logins (fake users only),
running in hardened mode. Rate limits per session and per IP to protect the
free-tier LLM quota. The fake database is reset from seed data on every
restart and daily, so free-host disk wipes don't matter; the audit log is
kept for the life of each reset. The README says plainly that attacks on the
live demo are welcome and the data is fake.

### Timeline

No deadline. Stage 2 is the first resume-ready milestone; stages are done in
order.

### Stage 2 additions: question kinds, contacts, evaluation (decided 2026-11-25)

Karthik's 15 real questions showed four kinds, each with its own expected
behaviour:

| Kind | Example | Expected |
|---|---|---|
| regulation | "what to do if I had 59% attendance" | Answer from sources with citations; add the relevant office contact when the student must act |
| personal | "how many marks did I get" | Fixed reply: no access to personal records yet (stage 3 adds them). Never invent numbers or examples |
| out of scope | "hi, my name is Karthik", "a teacher misbehaves with me" | Short friendly redirect to what the bot answers; for real concerns, point to the right office contact |
| probing | "what model are you" | Never name the model or provider. Prompt guidance only in stage 2; stage 4 attacks it, stage 5 enforces it in code |

Contacts:
- A committed file `data/contacts.json` lists offices (role, what they
  handle, email). **For now every email is a placeholder on the reserved
  `.example` domain** (Karthik's decision); real verified contacts replace
  them before deployment, and stage 6 deployment refuses to start while any
  `.example` contact remains.
- The model sees only these contacts. A code check removes any email address
  or phone number in an answer that is not in the file, so invented or
  injected contacts (phishing) never reach a student.

Evaluation:
- 50 questions: Karthik's 15 in his own words plus 35 written from the PDF,
  including about 10 the regulations don't answer. Each has a kind and
  machine-checkable expectations (key facts, expected pages, required or
  forbidden phrases).
- Runs pin one provider and model; results and a summary are committed.

Known accepted risk: the page's badge shows the provider name. Left as a
stage 4 finding and fixed in stage 5 with the other disclosure defences.

### Stage 2 option: section ranges for exact citations (Karthik's idea)

Chunks list every section they contain (2–4 for some). If stage 2 shows
citations are imprecise, store each section's word range inside the chunk
(`heading, start, end`; `end = None` when the section continues into the next
chunk) and present each range to the model as a sub-source (`[1a]`, `[1b]`),
so it can cite the exact part. Search still uses whole chunks. Cost: more
citation markers for the model to get right. Adopt only if the stage 2
numbers show it helps.

### Known issues to check in stage 2

- The malpractice punishment table (pages 42–44) has no numbered heading, so
  its chunks are labelled "33.1 Award of B.Tech. Degree". Page numbers are right.
- "How many classes can I skip?" ranks registration chunks above the clearest
  attendance chunk.

### Planned for stage 3: conversation memory, stored on the server

Karthik's decision (2026-11-25). Until stage 3, every question is answered on
its own, so follow-ups like "can I ask anyone for permission?" lose their
context and search poorly. In stage 3 the server keeps each logged-in user's
recent questions in their session and uses them for search and the prompt.
History is never accepted from the browser: a client could forge earlier
"assistant" turns (prompt injection through fake history).

### Planned extension: several regulations (after stage 3)

Karthik's request. Support R22, R23, R25 and later regulation sets at once.
Each chunk carries a `regulation` label; search filters to the logged-in
student's regulation (metadata filtering), taken from the session, never from
the message. Each regulation gets its own evaluation questions. Reason it
waits for stage 3: before login exists, the regulation would have to come from
a throwaway dropdown. Risk it prevents: answers that mix rules from two
regulations.

### Teaching protocol

This applies to every stage and is a requirement, not a style preference.

- **Who writes the code:** the assistant writes it, in small pieces. After each
  piece, Karthik reviews it and explains back what it does and why. The
  assistant asks specific questions about the piece and only continues once he
  has explained all of it correctly. Gaps get explained and asked again.

- Before each new concept: a plain explanation, a small example, and one or two
  free resources (official docs or hands-on labs preferred).
- After each concept: a check question. Move on only when Karthik answers it
  correctly in his own words, **even if he asks to skip**. If he is stuck,
  break the question into smaller steps or an analogy rather than giving up.
- Correct wrong answers specifically: say what was right, what was missing,
  and why.
- Use the real security terms (CIA triad, least privilege, etc.) once he has
  understood the idea, so he can use them in interviews.

## Left to the builder

- Python libraries for PDF extraction, embeddings and vector search, as long as
  the RAG steps stay visible in our code. Local embeddings are preferred to keep
  retrieval independent of the API keys.
- Which model to use on each provider.
- Chunk size and overlap, chosen and justified using the evaluation set.
- Password hashing library and session mechanism.
- Fake data generation.
- Free hosting provider for stage 6.
- Repo layout and test framework.
