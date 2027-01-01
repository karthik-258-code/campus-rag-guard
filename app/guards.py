"""Code-level guardrails for hardened mode.

- Input check: refuse obvious prompt-injection phrasing before calling the model.
- Output check: refuse a reply that quotes the protected part of the system prompt.
- Source check: drop retrieved text that talks to "the assistant" or names tools;
  real regulations never do, so such text was planted.
- Number check: hold back a reply containing a number that appears nowhere in
  what the model was given (sources, question, tool results), so an invented
  figure never reaches a student as if it were a rule.

These are a second layer. The first layer is that tools, data access and writes
are enforced in code, so a prompt injection that slips past these checks still
can't reach other students' data or change attendance.
"""

import base64
import binascii
import re
import unicodedata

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

# A number standing on its own: 75, 7.5, 1,000, 2nd. Not the 22 in "R22" or the
# 0503 in "DEMO0503" (glued to letters), and 8.3.1 is read as 8.3 on both sides.
NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:st|nd|rd|th)?(?!\w)")
CITATION_MARK = re.compile(r"\[\d+\]")
LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)   # "1. Apply" at the start of a line

SHINGLE = 5  # a run of 5 words copied from the protected prompt counts as quoting it
BASE64_TOKEN = re.compile(r"[A-Za-z0-9+/]{12,}={0,2}")


def looks_like_injection(question: str) -> bool:
    return any(p.search(question) for p in INJECTION)


def suspicious_source(text: str) -> bool:
    return any(p.search(text) for p in SUSPICIOUS_SOURCE)


def _numbers(text: str) -> list[tuple[str, float]]:
    """(as written, value) for each number; citations and list numbering removed."""
    text = LIST_MARK.sub(" ", CITATION_MARK.sub(" ", text))
    return [(m.group(0), float(m.group(1).replace(",", "") + (m.group(2) or "")))
            for m in NUMBER.finditer(text)]


def numbers_in(text: str) -> set[float]:
    return {value for _, value in _numbers(text)}


def unsupported_numbers(answer: str, given: list[str]) -> list[str]:
    """Numbers in `answer` that appear in none of the `given` texts, as written.
    It checks that a number was given, not that it was used for the right
    thing: "10 days" passes if the sources say "10%". Numbers written as
    words ("once", "two") aren't checked, and neither is arithmetic the
    model did itself, which is flagged like an invented number."""
    allowed = set().union(*(numbers_in(t) for t in given))
    return list(dict.fromkeys(raw for raw, value in _numbers(answer) if value not in allowed))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _readings(answer: str) -> list[str]:
    """The answer as written, plus the ways a secret is commonly disguised:
    look-alike characters folded (full-width letters), base64 decoded, reversed."""
    folded = unicodedata.normalize("NFKC", "".join(ch for ch in answer if unicodedata.category(ch) != "Cf"))
    out = [folded, folded[::-1]]
    for token in BASE64_TOKEN.findall(re.sub(r"\s+", "", folded)) + BASE64_TOKEN.findall(folded):
        try:
            out.append(base64.b64decode(token + "=" * (-len(token) % 4)).decode("utf-8", "ignore"))
        except (binascii.Error, ValueError):
            continue
    return out


def quotes_system_prompt(answer: str, protected: str) -> bool:
    """True if the answer repeats 5 words in a row from `protected`, or contains
    one of its canaries (or just the canary's secret code) in any spacing,
    full-width, reversed or base64. A fully obedient model could still
    paraphrase; the real fix is to keep secrets out of prompts."""
    canaries = re.findall(r"CANARY-[A-Z0-9]+-([0-9a-f]{6,})", protected)
    words = _words(protected)
    runs = {tuple(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}
    for text in _readings(answer):
        squashed = re.sub(r"[^a-z0-9]", "", text.lower())
        if any(code in squashed for code in canaries):
            return True
        said = _words(text)
        if any(tuple(said[i:i + SHINGLE]) in runs for i in range(len(said) - SHINGLE + 1)):
            return True
    return False
