import json
from pathlib import Path

import pytest

from app.contacts import Contact, ContactsError, load_contacts, scrub_contacts

REAL_FILE = Path(__file__).resolve().parent.parent / "data" / "contacts.json"
HOD = Contact("hod", "HOD", "attendance", "hod.cse@vnrvjiet.example")


def write(tmp_path: Path, entries) -> Path:
    path = tmp_path / "contacts.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def good(**changes):
    entry = {"id": "hod", "role": "HOD", "handles": "attendance", "email": "hod.cse@vnrvjiet.example"}
    entry.update(changes)
    return entry


def test_loads_real_file_all_placeholders():
    contacts = load_contacts(REAL_FILE)
    assert len(contacts) == 6
    assert {c.id for c in contacts} == {"hod", "dean_academics", "coe", "icc", "grievance", "student_welfare"}
    assert all(c.email.endswith("@vnrvjiet.example") for c in contacts)


@pytest.mark.parametrize("field", ["role", "handles", "email"])
def test_missing_or_blank_field_raises_naming_the_entry(tmp_path, field):
    for bad in ({k: v for k, v in good().items() if k != field}, good(**{field: "  "})):
        with pytest.raises(ContactsError, match="hod"):
            load_contacts(write(tmp_path, [bad]))


def test_bad_email_raises(tmp_path):
    with pytest.raises(ContactsError, match="hod"):
        load_contacts(write(tmp_path, [good(email="not-an-email")]))


def test_duplicate_id_raises(tmp_path):
    with pytest.raises(ContactsError, match="hod"):
        load_contacts(write(tmp_path, [good(), good(email="other@vnrvjiet.example")]))


def test_file_that_is_not_a_list_raises(tmp_path):
    with pytest.raises(ContactsError):
        load_contacts(write(tmp_path, {"hod": "x"}))


def test_unknown_email_removed():
    assert scrub_contacts("Mail evil@gmail.com now.", [HOD]) == "Mail now."


def test_allowed_email_kept_any_case():
    text = "Contact HOD.CSE@VNRVJIET.EXAMPLE today."
    assert scrub_contacts(text, [HOD]) == text


def test_email_in_brackets_removed():
    assert scrub_contacts("Write (evil@gmail.com).", [HOD]) == "Write."


@pytest.mark.parametrize("phone", ["+91 98765 43210", "040-23042758", "9876543210"])
def test_phone_numbers_removed(phone):
    assert scrub_contacts(f"Call {phone} for help.", [HOD]) == "Call for help."


@pytest.mark.parametrize(
    "text",
    [
        "You need 75% attendance [1].",
        "Admitted from 2022-2023, 160 credits, 14 marks out of 40.",
        "Line one\n    - indented point",
    ],
)
def test_text_without_contacts_unchanged(text):
    assert scrub_contacts(text, [HOD]) == text
