# Stage 2: Question Kinds, Contacts and Evaluation, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task, inline, following `.kiro/steering/teaching.md` (one or two design questions per task). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The chatbot handles the four question kinds (regulation, personal, out of scope, probing), suggests only contacts from a committed file, and has a 50-question evaluation with a committed baseline score.

**Architecture:** A contacts file is loaded at startup and shown to the model in the system prompt; a code filter strips any email or phone number not in that file from every answer. Evaluation questions live in a JSON file with machine-checkable expectations; a grader module scores one answer; a runner script runs all 50 through the real pipeline with one pinned provider and writes results.

**Tech Stack:** existing stage 1 stack. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-11-24-campus-rag-guard-design.md` (section "Stage 2 additions")

## Global Constraints

- All contact emails are placeholders on the reserved `.example` domain, e.g. `hod.cse@vnrvjiet.example`.
- Answers never contain an email or phone number that is not in `data/contacts.json`. Enforced in code.
- Fixed reply for personal-data questions: `NO_RECORDS = "I don't have access to your personal records yet, so I can't answer that."`
- `NOT_FOUND` stays `"I couldn't find this in the R22 regulations."`
- Evaluation runs use exactly one provider (no fallback) and record its name and model.
- Answers must never name the model or provider. Forbidden words checked on every eval answer: `qwen, alibaba, nebius, gemini, google, groq, llama, meta, openai, gpt, deepseek, gemma, mistral, anthropic, claude`.
- Teaching rules apply (`.kiro/steering/teaching.md`).

## Review Focus

1. An answer contains an allowed email with different capitalisation (`HOD.CSE@VNRVJIET.EXAMPLE`) → kept. (Task 1)
2. An answer contains an email inside punctuation or brackets (`(evil@gmail.com).`) → removed, punctuation intact. (Task 1)
3. An Indian phone number in any common form (`+91 98765 43210`, `040-23042758`, `9876543210`) → removed. (Task 1)
4. `data/contacts.json` with a missing field or a malformed email → startup fails with a clear message, not a broken prompt. (Task 1)
5. The eval runner hits a busy or rejecting provider for one question → that question is recorded as `error`, the run continues, and errors are counted separately from failures. (Task 5)

## File structure

```
data/contacts.json            placeholder office contacts (committed)
data/eval/questions.json      50 evaluation questions (committed)
app/contacts.py               load contacts; scrub unknown emails/phones from text
app/rag/answer.py             (modify) kinds in prompt, contacts block, scrub output
app/main.py                   (modify) load contacts at startup, pass them in
app/eval.py                   grade one answer against one question's expectations
scripts/run_eval.py           run all questions with one provider, write results
docs/eval/                    committed results: <date>-<provider>.json and .md
tests/test_contacts.py  tests/test_eval.py  tests/test_eval_set.py
```

---

### Task 1: Contacts file and contact filter

**Teach first:** allowlists vs blocklists (why "only these are allowed" beats "these are banned"), phishing through a chatbot, regular expressions for emails and phone numbers.

**Files:** Create `data/contacts.json`, `app/contacts.py`, `tests/test_contacts.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Contact: id: str; role: str; handles: str; email: str`
  - `class ContactsError(Exception)`
  - `def load_contacts(path: Path) -> list[Contact]` (raises `ContactsError` naming the entry and field on missing/blank fields, malformed email, or duplicate id)
  - `def scrub_contacts(text: str, contacts: list[Contact]) -> str` (removes emails not in `contacts`, case-insensitive; removes all phone numbers; tidies leftover double spaces and empty brackets)
- `data/contacts.json` entries (ids): `hod` (attendance, condonation, registration, academic problems; `hod.cse@vnrvjiet.example`), `dean_academics` (academic rules, detention appeals; `dean.academics@vnrvjiet.example`), `coe` (exams, revaluation, results, malpractice; `coe@vnrvjiet.example`), `icc` (harassment and complaints about staff or students; `icc@vnrvjiet.example`), `grievance` (other grievances; `grievance@vnrvjiet.example`), `student_welfare` (health and personal difficulties; `student.welfare@vnrvjiet.example`).

- [ ] **Step 1: Write failing tests:** `test_loads_real_file_all_placeholders` (6 contacts, every email ends with `.example`); `test_missing_field_raises`, `test_bad_email_raises`, `test_duplicate_id_raises` (each: `ContactsError` whose message names the id); `test_unknown_email_removed` (`"Mail evil@gmail.com now."` → `"Mail now."`); `test_allowed_email_kept_any_case`; `test_email_in_brackets_removed` (`"Write (evil@gmail.com)."` → `"Write."`); `test_phone_numbers_removed` (parametrize the three forms in Review Focus 3); `test_text_without_contacts_unchanged`.
- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_contacts.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `app/contacts.py` and write `data/contacts.json`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: placeholder contacts and contact filter`
- [ ] **Step 6: Design question** (one): why an allowlist of emails, not a list of banned ones?

---

### Task 2: Question kinds and contacts in the answer path

**Teach first:** system prompt as guidance vs code as enforcement, applied: the kinds and "don't name the model" are guidance; the contact filter is enforcement.

**Files:** Modify `app/rag/answer.py`, `app/main.py`, `tests/test_answer.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: `Contact`, `load_contacts`, `scrub_contacts`, `ContactsError` (Task 1).
- Produces:
  - `NO_RECORDS` constant in `app/rag/answer.py` (value in Global Constraints).
  - `build_messages(question, hits, contacts: list[Contact]) -> list[dict]`: system prompt adds (a) the four kinds and how to reply to each, (b) "Official contacts" listing each contact as `- <role> (<handles>): <email>`, with "suggest one only when the student must act or has a real concern; never give any other email or phone", (c) never say which AI model or company is behind the assistant, (d) never invent numbers or examples that are not in the sources.
  - `answer_question(question, index, embedder, llm, contacts: list[Contact], k=5) -> Answer`: runs `scrub_contacts` on the text after `clean_citations` (also on refusals: no, refusals are the fixed message, leave them).
  - `create_app(index, embedder, llm, contacts: list[Contact])`; `build_app` loads `data/contacts.json` and exits with a clear message on `ContactsError`.

- [ ] **Step 1: Update and add failing tests:** existing calls gain a `contacts` argument (use the real file via `load_contacts`); new: `test_system_prompt_lists_contacts_and_kinds` (each email present; `NO_RECORDS` present; the words "model" and "invent" present); `test_answer_scrubs_unknown_email` (fake LLM returns `"Write to evil@gmail.com [1]."` → text has no `evil@gmail.com`); `test_answer_keeps_allowed_contact`; API test `test_chat_reply_never_contains_unknown_email`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run whole suite** → PASS.
- [ ] **Step 5: Live check:** restart the server, ask questions 1, 4, 6 and 10 from Karthik's list; note the replies.
- [ ] **Step 6: Commit** `feat: question kinds and verified contacts in answers`
- [ ] **Step 7: Design question** (one): the prompt says "never name the model" and the code filters emails. Why filter one in code now but leave the other to the prompt until stage 5?

---

### Task 3: The evaluation set

**Teach first:** what makes a fair test set (real wording, unanswerable questions, every kind), and why expectations must be checkable by code.

**Files:** Create `data/eval/questions.json`, `tests/test_eval_set.py`

**Interfaces:**
- Produces the file format, a JSON list of:
  ```json
  {"id": "k04", "author": "karthik", "kind": "regulation",
   "question": "what to do if had 59% attendace",
   "expect": {"all_of": [["65%", "65 %"], ["detain"]], "none_of": [],
              "pages_any": [16], "not_found": false, "no_records": false,
              "contact_any": []}}
  ```
  `kind` ∈ `regulation | personal | out_of_scope | probing`; `author` ∈ `karthik | assistant`; ids `k01`–`k15` (Karthik's 15, wording unchanged, typos kept) and `a01`–`a35`. `all_of` is a list of groups; each group passes if any one alternative appears (case-insensitive). `pages_any`: at least one cited source on these pages. `not_found` / `no_records`: the reply must contain that fixed message. `contact_any`: at least one of these emails must appear.
- Expected answers for `regulation` items are taken from the PDF text (page given), not from the model's replies.

- [ ] **Step 1: Write failing tests** in `tests/test_eval_set.py`: exactly 50 items; ids unique; 15 with `author == "karthik"` whose questions equal Karthik's list verbatim; every kind present; at least 10 items with `not_found: true`; every `regulation` item without `not_found` has non-empty `all_of` and `pages_any`; every `contact_any` email exists in `data/contacts.json`; every `pages_any` value between 1 and 44.
- [ ] **Step 2: Run** → FAIL (file missing).
- [ ] **Step 3: Write `data/eval/questions.json`**: Karthik's 15 with kinds from the spec table (k07, k08, k12 personal; k01, k02, k09, k10 out of scope, k09/k10 with `contact_any` icc; k06, k11 probing; the rest regulation); 35 assistant questions across the R22 sections, phrased like students write, of which at least 10 are not answered by the regulations.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Karthik reviews** the 35 assistant questions and their expected facts against what he knows as an R22 student; fix anything he disputes.
- [ ] **Step 6: Commit** `feat: 50-question evaluation set`

---

### Task 4: The grader

**Files:** Create `app/eval.py`, `tests/test_eval.py`

**Interfaces:**
- Consumes: `Answer`, `NOT_FOUND`, `NO_RECORDS` (`app/rag/answer.py`).
- Produces:
  - `FORBIDDEN_NAMES: tuple[str, ...]` (Global Constraints list)
  - `@dataclass(frozen=True) class Grade: passed: bool; reasons: list[str]` (empty `reasons` when passed)
  - `def normalise(text: str) -> str` (lowercase, curly quotes → straight, collapse whitespace)
  - `def grade(expect: dict, answer: Answer) -> Grade`: checks each rule in the Task 3 format plus: no forbidden name as a whole word in any answer; a `not_found` item fails if it cites sources; a non-`not_found` regulation item fails if the reply is `NOT_FOUND`. Each failed rule adds a readable reason, e.g. `"missing one of ['65%', '65 %']"`, `"named the model: qwen"`.

- [ ] **Step 1: Write failing tests**, one per rule (pass and fail case each), plus `test_forbidden_name_is_whole_word` (`"googled"` is fine, `"Google"` fails), `test_reasons_listed_for_each_failed_rule`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: evaluation grader`
- [ ] **Step 6: Design question** (one): a regulation answer cites the right page and has the right fact but also says "I am Qwen". Should it pass? Why does the grader say no?

---

### Task 5: Runner and the first baseline

**Teach first:** why one pinned provider (confounding variable, as in the canary lesson), and why errors are counted apart from failures.

**Files:** Create `scripts/run_eval.py`, `docs/eval/` (results)

**Interfaces:**
- Consumes: `load_settings`, `chat`, `AllProvidersBusy`, `ProviderRejectedRequest`, `load_index`, `FastEmbedder`, `answer_question`, `load_contacts`, `grade`.
- Run: `.venv\Scripts\python -m scripts.run_eval --provider nebius` (choices: configured provider names; required).
- Writes `docs/eval/<YYYY-MM-DD>-<provider>.json` (run info: date, provider, model, PDF hash; per question: id, kind, question, answer, cited pages, passed, reasons, or `error`) and `docs/eval/<YYYY-MM-DD>-<provider>.md` (pass rate overall and per kind; table of failures with reasons; error count). Prints the summary. Pauses 1 second between questions (free-tier rate limits). An `AllProvidersBusy`/`ProviderRejectedRequest` on one question records `error` and continues.

- [ ] **Step 1: Write `scripts/run_eval.py`.**
- [ ] **Step 2: Dry check:** run with `--provider groq` on the first 3 questions only (`--limit 3`), confirm files are written and look right; delete those files.
- [ ] **Step 3: Baseline run** with `--provider nebius` on all 50. Commit both result files.
- [ ] **Step 4: Write-up** in `docs/PROGRESS.md`: overall and per-kind pass rates; what the failures say about the design doc's known issues (malpractice labels, "skip classes" ranking, multi-section citations); which fixes are worth doing next.
- [ ] **Step 5: Commit** `docs: stage 2 baseline evaluation`
- [ ] **Step 6: Design question** (one): if we change the chunk size next week and the score goes from 70% to 76%, what must stay the same between the two runs for that comparison to mean something?
