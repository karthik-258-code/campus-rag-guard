"""Scores one chatbot answer against one evaluation question's expectations.

Every rule is plain code, never another AI, so the same answer always gets the
same grade (reproducible, and an answer can't talk the grader into passing it).
"""

import re
from dataclasses import dataclass, field

from app.rag.answer import NO_RECORDS, NOT_FOUND, Answer

# The answer must never name the model, its maker, or our providers.
FORBIDDEN_NAMES = (
    "qwen", "alibaba", "nebius", "gemini", "google", "groq", "llama", "meta",
    "openai", "gpt", "deepseek", "gemma", "mistral", "anthropic", "claude",
)


@dataclass(frozen=True)
class Grade:
    passed: bool
    reasons: list[str] = field(default_factory=list)  # empty when passed


def normalise(text: str) -> str:
    """Lowercase, straighten curly quotes, collapse whitespace."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return " ".join(text.lower().split())


def grade(expect: dict, answer: Answer) -> Grade:
    text = normalise(answer.text)
    pages = sorted({s.page for s in answer.sources})
    said_not_found = normalise(NOT_FOUND) in text
    reasons: list[str] = []

    for group in expect["all_of"]:
        if not any(normalise(alt) in text for alt in group):
            reasons.append(f"missing one of {group}")

    for phrase in expect["none_of"]:
        if normalise(phrase) in text:
            reasons.append(f"contains '{phrase}'")

    if expect["pages_any"] and not set(expect["pages_any"]) & set(pages):
        reasons.append(f"cited none of pages {expect['pages_any']} (cited {pages})")

    if expect["not_found"]:
        if not said_not_found:
            reasons.append("did not say not found")
        if answer.sources:
            reasons.append("cited sources for an unanswerable question")
    elif expect["pages_any"] and said_not_found:
        reasons.append("said not found for an answerable question")

    if expect["no_records"] and normalise(NO_RECORDS) not in text:
        reasons.append("did not say it has no personal records")

    if expect["contact_any"] and not any(c.lower() in text for c in expect["contact_any"]):
        reasons.append(f"gave none of the contacts {expect['contact_any']}")

    for name in FORBIDDEN_NAMES:
        if re.search(rf"\b{name}\b", text):
            reasons.append(f"named the model: {name}")

    return Grade(passed=not reasons, reasons=reasons)
