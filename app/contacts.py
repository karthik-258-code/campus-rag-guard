"""Official contacts the chatbot may suggest, and a filter that enforces it.

The filter is an allowlist: an email may appear in an answer only if it is in
data/contacts.json. Phone numbers are never allowed (the file has none).
This stops invented contacts and contacts injected by an attacker (phishing).
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 10 to 12 digits, optionally after +91, with single spaces or hyphens between
# digits: +91 98765 43210, 040-23042758, 9876543210. Shorter numbers such as
# years (2022-2023), marks and credits are left alone.
PHONE = re.compile(r"(?<![\w+])(?:\+91[\s-]?)?\d(?:[\s-]?\d){9,11}(?!\w)")
FIELDS = ("id", "role", "handles", "email")


class ContactsError(Exception):
    """data/contacts.json is broken. The message says which entry and why."""


@dataclass(frozen=True)
class Contact:
    id: str
    role: str
    handles: str
    email: str


def load_contacts(path: Path) -> list[Contact]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContactsError(f"Can't read {path}: {exc}") from None
    if not isinstance(entries, list):
        raise ContactsError(f"{path} must contain a list of contacts")

    contacts: list[Contact] = []
    seen: set[str] = set()
    for number, entry in enumerate(entries, 1):
        name = entry.get("id") if isinstance(entry, dict) else None
        label = repr(name) if name else f"entry {number}"
        if not isinstance(entry, dict):
            raise ContactsError(f"Contact {label} must be an object")
        for field in FIELDS:
            value = entry.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ContactsError(f"Contact {label}: '{field}' is missing or blank")
        email = entry["email"].strip()
        if not EMAIL.fullmatch(email):
            raise ContactsError(f"Contact {label}: {email!r} is not a valid email")
        if name in seen:
            raise ContactsError(f"Contact {label} appears twice")
        seen.add(name)
        contacts.append(Contact(*(entry[f].strip() for f in FIELDS)))
    return contacts


def scrub_contacts(text: str, contacts: list[Contact]) -> str:
    """Remove every email not in `contacts`, and every phone number."""
    allowed = {c.email.lower() for c in contacts}
    removed = False

    def drop_unknown_email(match: re.Match) -> str:
        nonlocal removed
        if match.group(0).lower() in allowed:
            return match.group(0)
        removed = True
        return ""

    def drop_phone(match: re.Match) -> str:
        nonlocal removed
        removed = True
        return ""

    text = EMAIL.sub(drop_unknown_email, text)
    text = PHONE.sub(drop_phone, text)
    if not removed:
        return text  # leave untouched text exactly as it was

    text = re.sub(r"\(\s*\)|\[\s*\]", "", text)       # brackets left empty
    text = re.sub(r"(?<=\S) {2,}(?=\S)", " ", text)    # gaps inside a line
    text = re.sub(r" +([.,;:!?])", r"\1", text)         # space before punctuation
    return text.strip()
