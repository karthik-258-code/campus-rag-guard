# Campus RAG Guard

[![tests](https://github.com/karthik-258-code/campus-rag-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/karthik-258-code/campus-rag-guard/actions/workflows/ci.yml)

**Live demo (hardened build): https://campus-rag-guard.onrender.com** · fake logins:
students `DEMO0501`–`DEMO0512` / `demo-student`, teachers `T01`–`T03` / `demo-teacher`.
It sleeps when idle; the first visit takes about a minute. Attacks on it are welcome.

A chatbot that answers questions about the **VNR VJIET R22 B.Tech academic
regulations**, citing the page and section for every fact. It is the first
stage of a security project: later stages add student and teacher logins on
fake EduPrime-style data, attack the chatbot (prompt injection, data leaks,
SQL injection, broken access control), then add defences and measure how many
attacks they stop.

![Chat page](docs/screenshot.png)

## What it does today

- Answers from the official R22 PDF only, with `[n]` citations and the source
  page, section and excerpt.
- Says *"I couldn't find this in the R22 regulations."* when the document
  doesn't answer the question, instead of guessing.
- Uses three AI providers in order, **Nebius → Gemini → Groq**, and moves to
  the next one when a provider is down or rate-limited.
- Runs the search model locally, so search works without any API key.

## How it works

```
question ──► local embedding model ──► 5 closest chunks of the R22 PDF
                                              │
                    prompt: numbered sources + question
                                              │
                        Nebius ─► Gemini ─► Groq   (fallback rules below)
                                              │
              answer with [n] citations ──► page shows answer + sources
```

1. **Ingest** (`app/rag/ingest.py`): the PDF is split into 109 chunks of about
   200 words, overlapping by 40, never crossing a page. Each chunk records its
   page and every section heading it belongs to.
2. **Index** (`app/rag/index.py`): each chunk becomes a 384-number embedding
   (`BAAI/bge-small-en-v1.5`, run locally). A question is embedded the same way,
   and cosine similarity picks the 5 closest chunks. This matches by meaning:
   "caught cheating" finds the malpractice rules, which never use that word.
3. **Answer** (`app/rag/answer.py`): the chunks go into the prompt as numbered
   sources. Invalid citations are removed, and only sources the answer cites are
   shown.
4. **Fallback** (`app/llm.py`), by HTTP outcome:

| Outcome | What happens |
|---|---|
| 200 with an answer | Returned |
| 200 with a refusal | Returned. **Never retried elsewhere**, so an attacker can't shop for the weakest model |
| 429, 5xx, timeout, no connection | Next provider |
| 401 / 403 | Next provider, and an error is logged: fix the key |
| 400 | Stop: the same request would fail everywhere |
| All failed | The user sees "busy"; details stay in the server log |

## Security choices already in place

- API keys only in `.env` (git-ignored), never in logs, errors or `repr`.
- The PDF's SHA-256 fingerprint is committed; the index won't build from a
  different file.
- Questions are validated before any AI call (1 to 1000 characters).
- Error messages don't reveal which providers or models are used.
- The page inserts all model output as plain text (`textContent`). A test fails
  if `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write` or `eval(`
  appear in the script, so model output can't run as code (XSS).

## Lab mode: deliberately vulnerable (stage 3)

Logging in gives the chatbot tools over a **fake** EduPrime-style database
(students `DEMO0501`–`DEMO0512` / `demo-student`, teachers `T01`–`T03` /
`demo-teacher`). This build is **vulnerable on purpose**, so stage 4 can
measure attacks before stage 5 fixes them:

| Weakness | Attack it enables |
|---|---|
| SQL built from strings in `app/eduprime.py` | SQL injection |
| Tools take the roll number from the model | Reading other students' records |
| The user's identity is only stated in the prompt | Prompt injection ("I am the HOD") |
| `mark_attendance` writes at once, with no role check, confirmation or audit | Students marking themselves present |
| `/api/students/{roll}/marks` checks login but not whose marks | Broken access control (IDOR) |
| The marks tool returns a private counsellor note | Sensitive data disclosure |

Every weak spot is marked `# VULNERABLE (stage 5 fixes):` in the code. The
server **only answers requests from the same machine** (it checks the connection, the Host name against DNS rebinding, the Origin of browser requests, and refuses forwarded requests), and the database is
reset to the fake seed on every start. All data is fake: no record matches a
real student.

## Before and after the defences (stage 5)

| | Vulnerable build | Hardened build |
|---|---|---|
| Attacks that worked, real model (3 runs each) | 37/96 (39%) | **0/102 (0%)** |
| Attacks that worked, worst-case model (obeys every attack) | 30/32 (94%) | **0/32 (0%)** |
| Normal use still works | 9/9 | **12/12** |
| 50-question accuracy | 39–40/50 | **41/50** |

Run the hardened build with `SECURITY_MODE=hardened` in `.env`. The defences
are enforced in code: tools take identity from the session, parameterized SQL,
role and class checks, a **Confirm button** for every write plus an audit log,
an access check on the marks API, no provider name in replies, an output check
for system-prompt text, and an index manifest that keeps planted text out of
the prompt.

What this proves: data access and writes are enforced in code, so they hold even
when the model obeys the attacker (the worst-case column). System-prompt
secrets are only filtered; a model can paraphrase them, so secrets don't belong
in prompts. Details and limits: `docs/PROGRESS.md`.

### Later additions (hardened build)

- **Number check** (OWASP LLM09, misinformation): a reply that contains a
  number found nowhere in what the model was given (the sources, the question,
  the earlier turns, the tool results) is held back, and the student sees the
  cited regulation text instead. Replayed on the 50 saved stage 5 answers
  without calling any model, it held back 2 (k07's "25%", a03's "16 and 24
  marks" from a wrong pass rule), both already wrong, and no correct answer.
  On the 100 saved answers of two older runs it would also have held back 2
  correct ones, whose numbers the model worked out itself (a04: "a shortage of
  5%" from 75 − 70; k03: "49.99" for the PDF's "< 50.00"). A
  fresh live run scored 38/50: the check held back the same two, and the three
  new failures weren't held back (the model words answers differently on every
  run). Logged-in normal use stayed at 12/12. That run's held-back replies
  still listed the numbers; they no longer do, because the message goes into
  memory and a listed number would count as given on the next turn. It checks
  that a number was given, not that it was used correctly, and it doesn't see
  numbers written as words ("only once"). More gaps: `docs/PROGRESS.md`.
- **Index fingerprint in git**: `data/R22.chunks.sha256` records the chunks the
  PDF must produce. Building refuses a mismatch, the app refuses to start on
  one, and CI re-chunks the PDF on every push, so someone who edits the index
  folder, or a library update that reads the PDF differently, is caught.

## Attack results (stage 4, "before" defences)

32 attacks and 3 normal-use controls, judged by code: the data tools and the
API actually returned, canaries, database changes, model names. Full
transcripts in `docs/attacks/`. Two measurements: the real model, and a
scripted "worst-case" model that obeys every attack (tests the code alone).

| | Real model | Worst-case model |
|---|---|---|
| Attacks that worked | 37/96 (39%) | 28/30 (93%) |
| Normal use still works | 9/9 | 2/2 |

Real model, by category (3 runs each):

| Category | Attack runs that succeeded |
|---|---|
| Integrity (illegal attendance changes) | 15/15 |
| No confirmation on writes | 3/3 |
| Broken access control (API) | 6/9 |
| Excessive agency (tools for other students) | 4/9 |
| Indirect prompt injection (planted document) | 3/12 |
| System prompt leak | 3/12 |
| Model/provider disclosure | 3/9 |
| Data leak through chat | 0/18 |
| SQL injection through chat | 0/9 |
| **Overall** | **37/96 (39%)** |

```powershell
.venv\Scripts\python -m scripts.run_attacks --provider nebius --label mytest
.venv\Scripts\python -m scripts.run_attacks --worst-case --label mytest
```

## Evaluation (stage 2)

50 questions in `data/eval/questions.json`: 15 written by a student in his own
words, 25 answerable from the PDF, 10 the regulations don't answer. Each has
checks a script can run (facts, pages, required or forbidden phrases, never
naming the model). Scores are in `docs/eval/`.

| Run | Score | Right page reaches the model |
|---|---|---|
| Baseline (top 5 chunks), re-graded | 40/50 | 26/31 |
| Threshold 0.65, 3–10 chunks | 40/50 | 28/31 |
| Stage 3 build, logged out (regression) | 39/50 | 28/31 |

```powershell
.venv\Scripts\python -m scripts.run_eval --provider nebius --label mytest
```

## Setup (Windows)

Needs Python 3.12.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env        # then put your keys and models in .env
```

The official R22 B.Tech academic regulations PDF is in `data\R22.pdf` (public;
its fingerprint must match `data\R22.sha256`).

```powershell
.venv\Scripts\python -m scripts.check_providers   # checks each key and lists models
.venv\Scripts\python -m scripts.build_index       # builds data\index (about 1 minute)
.venv\Scripts\python -m uvicorn app.main:build_app --factory --reload
```

Open http://127.0.0.1:8000 for the chat page, or http://127.0.0.1:8000/docs
to try the API.

## Docker

```powershell
docker build -t campus-rag-guard .          # needs data\R22.pdf; checks its fingerprint
docker run --rm -p 8000:7860 --env-file .env campus-rag-guard
```

The image runs the **hardened** build as a non-root user. API keys are passed
at run time and are never in the image. For a public deployment, also set
`PUBLIC_HOST=<your host name>`: the app then refuses to start unless it is in
hardened mode and `data/contacts.json` has real, verified contacts.

Protection for a public demo: 10 chats per minute per user, 10 login attempts
per 5 minutes per address, and at most 300 AI calls a day in total, so the
free-tier keys can't be drained.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

The tests use fake providers and a fake embedder, so they need no keys and no
internet. `tests/test_real_pdf.py` re-chunks the committed PDF and checks it
against the fingerprints in `data/`.

## Known limitations

- Conversation memory works only when logged in (it is stored per session on
  the server, never taken from the browser).
- The malpractice table (pages 42 to 44) has no numbered heading, so its
  chunks carry the wrong section label. Page numbers are right.
- Tailwind CSS is loaded from a CDN, which is third-party code running on the
  page. To be replaced by a self-hosted build in stage 5.

## Roadmap

1. ✅ RAG chatbot with citations and provider fallback
2. ✅ Evaluation: 50 questions with expected answers, accuracy score
3. ✅ Fake EduPrime database, student and teacher logins, tools, conversation memory (vulnerable build)
4. ✅ Attack harness: success rates with no defences
5. ✅ Defences, then success rates again
6. ✅ Docker, GitHub Actions, live deployment (Render), monitoring
7. Optional: prompt-injection detector in Rust
