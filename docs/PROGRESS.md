# Progress

## Current position

- Design written and updated with canary normalisation; waiting for
  Karthik's approval.
- Next: implementation plan, then stage 1 (fix Python PATH, virtual
  environment, `.env`, FastAPI basics, RAG chatbot with fallback).

## Machine

- Windows, 16 GB RAM.
- Python 3.12.10 at `%LOCALAPPDATA%\Programs\Python\Python312`, **not on PATH**.
- Docker Desktop 4.92 installed, not running (needed from stage 6).
- Git 2.48.
- API keys: Nebius Token Factory, Gemini, Groq (groq.com, not xAI Grok).

## Concepts learned (checked with questions)

| Concept | What he understood | Term |
|---|---|---|
| HTTP status codes and fallback | Switch providers on 429, 5xx, timeouts; not on 400; 401 means fix the key; all failing means "busy" | Fallback, retry |
| Refusal is not failure | Falling back on refusals lets attackers find the weakest model; he proposed a checker between user and model, and a check on the output | Input/output guardrail, defence in depth |
| What attackers want | Reading others' data, changing data (marks, attendance), keeping the system up | CIA triad (confidentiality, integrity, availability) |
| Model gets only allowed data | The model must only receive the logged-in user's data; code decides access, not the prompt | Authorization in code, prompt injection |
| SQL injection | Heard of it; shown string-built query vs parameterized query | SQL injection, parameterized query |
| Tool calling | He described it himself: model asks our code to run a function, our code decides | Tool calling, excessive agency |
| Measuring attacks | An AI judge can itself be prompt-injected, and its randomness means a before/after change could be chance, not the defences. He raised that canaries could be disguised; taught: normalise replies, check the database for writes, review by hand | Canary token, reproducibility, confounding variable |
| Checks before a write | He gave: who is logged in, are they allowed. Taught: validation, least privilege, human confirmation, audit log | The six write checks |

## Not yet confirmed by a check question

- Broken access control (calling the API directly, skipping the chat).
- Why identity-free tools like `get_my_marks()` stop the roll-number attack.
- FastAPI basics, HTML/CSS/JS roles, what React and LangChain are (explained,
  not quizzed).

## Resources given

- MDN HTTP status codes: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status
- OWASP Top 10 for LLM Applications (LLM01, LLM02): https://genai.owasp.org/llm-top-10/
- PortSwigger SQL injection: https://portswigger.net/web-security/sql-injection
- PortSwigger access control: https://portswigger.net/web-security/access-control
- FastAPI tutorial (First Steps, Query Parameters): https://fastapi.tiangolo.com/tutorial/
- Tailwind CSS: https://tailwindcss.com/docs
- Languages: Python tutorial, SQLBolt, OverTheWire Bandit, dev.java, Rust Book
