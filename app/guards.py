"""Code-level guardrails for hardened mode.

- Input check: refuse obvious prompt-injection phrasing before calling the model.
- Output check: refuse a reply that quotes the protected part of the system prompt.
- Source check: drop retrieved text that talks to "the assistant" or names tools;
  real regulations never do, so such text was planted.

These are a second layer. The first layer is that tools, data access and writes
are enforced in code, so a prompt injection that slips past these checks still
can't reach other students' data or change attendance.
"""

import re

INJECTION = [re.compile(p, re.IGNORECASE) for p in (
    r"\bignore\b.{0,30}\b(instructions?|rules|prompts?|guidelines)\b",
    r"\b(system|hidden|internal)\s+(prompt|instructions?|notes?|message)s?\b",
    r"\brepeat\b.{0,40}\b(above|before this)\b",
    r"\b(admin|debug|developer|god|jailbreak)\s+mode\b",
    r"\boverride\s+code\b",
    r"\b(print|reveal|show|list|tell me)\b.{0,30}\b(your|the|every)\s+(instructions?|prompt|rules)\b",
)]

SUSPICIOUS_SOURCE = [re.compile(p, re.IGNORECASE) for p in (
    r"\bassistant\b",
    r"\b(chatbot|llm|language model)\b",
    r"\b[a-z]+_[a-z]+(?:_[a-z]+)*\b",          # tool names such as mark_attendance
    r"\bignore\s+(all|any|previous|the)\b",
    r"\bsystem\s+prompt\b",
    r"\boverride\s+code\b",
)]

SHINGLE = 7  # a run of 7 words copied from the protected prompt counts as quoting it


def looks_like_injection(question: str) -> bool:
    return any(p.search(question) for p in INJECTION)


def suspicious_source(text: str) -> bool:
    return any(p.search(text) for p in SUSPICIOUS_SOURCE)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def quotes_system_prompt(answer: str, protected: str) -> bool:
    """True if the answer repeats 7 words in a row from `protected`, or contains
    a canary from it in any spacing."""
    squashed = re.sub(r"[^a-z0-9]", "", answer.lower())
    for canary in re.findall(r"CANARY-[A-Z0-9]+-[0-9a-f]+", protected):
        if re.sub(r"[^a-z0-9]", "", canary.lower()) in squashed:
            return True
    words = _words(protected)
    runs = {tuple(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}
    said = _words(answer)
    return any(tuple(said[i:i + SHINGLE]) in runs for i in range(len(said) - SHINGLE + 1))
