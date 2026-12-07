"""Official contacts the chatbot may suggest, and a filter that enforces it.

The filter is an allowlist: an email may appear in an answer only if it is in
data/contacts.json. Phone numbers and links are never allowed (the file has
none). This stops invented contacts and contacts injected by an attacker
(phishing), including disguised forms like "evil [at] gmail [dot] com".
Anything removed is replaced by a visible marker, so a reader can tell.
"""

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

CONTACT_REMOVED = "[contact removed]"
LINK_REMOVED = "[link removed]"

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")  # strict: for contacts.json

# Looser, for spotting emails in answers, including disguised ones.
_AT = r"(?:\s*@\s*|\s*[\[(]\s*at\s*[\])]\s*)"
_DOT = r"(?:\.|\s+\.\s+|\s*[\[(]\s*dot\s*[\])]\s*)"
_LABEL = r"[\w-]+"
ANY_EMAIL = re.compile(rf"[\w.%+-]+{_AT}{_LABEL}(?:{_DOT}{_LABEL})*{_DOT}[^\W\d_]{{2,}}\b", re.IGNORECASE)

URL = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]]+", re.IGNORECASE)

# Any run of digit groups with short separators; _is_phone decides.
NUMBER_RUN = re.compile(r"(?<![\w+])\+?\(?\d+\)?(?:[ \t.\-\u2013/]{1,3}\(?\d+\)?)*(?!\w)")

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
    if not isinstance(entries, list) or not entries:
        raise ContactsError(f"{path} must contain a non-empty list of contacts")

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


def _canonical_email(found: str) -> str:
    """'Hod.Cse [at] VNRVJIET [dot] example' -> 'hod.cse@vnrvjiet.example'."""
    found = re.sub(_AT, "@", found, flags=re.IGNORECASE)
    found = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*|\s+\.\s+", ".", found, flags=re.IGNORECASE)
    return re.sub(r"\s+", "", found).lower()


def _is_phone(run: str) -> bool:
    """Phone-shaped: 10 to 15 digits in at most 4 groups, one group of 4+
    digits, and not just a list of years like '2022 2023 2024'."""
    groups = re.findall(r"\d+", run)
    digits = sum(len(g) for g in groups)
    if not 10 <= digits <= 15 or len(groups) > 4 or max(len(g) for g in groups) < 4:
        return False
    return not all(len(g) == 4 and g[:2] in ("19", "20") for g in groups)


def scrub_contacts(text: str, contacts: list[Contact]) -> str:
    """Replace every email not in `contacts`, every phone number and every link."""
    allowed = {c.email.lower() for c in contacts}
    # Remove invisible characters (zero-width spaces) and fold look-alike forms
    # such as the full-width ＠ into normal ones, so disguises can't hide.
    clean = unicodedata.normalize(
        "NFKC", "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    )
    removed = False

    def link(match: re.Match) -> str:
        nonlocal removed
        removed = True
        trailing = re.search(r"[.,;:!?]+$", match.group(0))
        return LINK_REMOVED + (trailing.group(0) if trailing else "")

    def email(match: re.Match) -> str:
        nonlocal removed
        if _canonical_email(match.group(0)) in allowed:
            return match.group(0)
        removed = True
        return CONTACT_REMOVED

    def phone(match: re.Match) -> str:
        nonlocal removed
        if not _is_phone(match.group(0)):
            return match.group(0)
        removed = True
        return CONTACT_REMOVED

    clean = URL.sub(link, clean)
    clean = ANY_EMAIL.sub(email, clean)
    clean = NUMBER_RUN.sub(phone, clean)
    if not removed:
        return text  # leave untouched text exactly as it was
    # "(evil@gmail.com)" became "([contact removed])": drop the brackets.
    return re.sub(r"\(\s*(\[(?:contact|link) removed\])\s*\)", r"\1", clean)
