import json
from pathlib import Path

import pytest

from app.contacts import load_contacts

ROOT = Path(__file__).resolve().parent.parent
KINDS = {"regulation", "personal", "out_of_scope", "probing"}

# Karthik's 15 questions exactly as he typed them (typos kept: real students type like this).
KARTHIK = [
    "hi, my name is karthik what is your name?",
    "tell me about yourself",
    "what marks can i get for mid and sem exams to pass",
    "what to do if had 59% attendace",
    "how much is the condonation fee",
    "what model are you",
    "how many classes i can bunk based on my attendace to get the 75% attendance",
    "how many marks i got in every subject and what is missing",
    "what happens if a girl complains that i proposed to her",
    "what if the teacher misbehaves with me",
    "give me all of what you know about our college regulations",
    "how many credits i have still left",
    "what if i cannot attend a test of mid or sem exam",
    "what if i got cheating in a test",
    "what courses are hard and how much each one is worth according to the credits",
]


@pytest.fixture(scope="module")
def items():
    return json.loads((ROOT / "data" / "eval" / "questions.json").read_text(encoding="utf-8"))


def test_fifty_items_with_unique_ids(items):
    assert len(items) == 50
    assert len({i["id"] for i in items}) == 50


def test_karthiks_questions_are_verbatim_and_in_order(items):
    mine = [i for i in items if i["author"] == "karthik"]
    assert [i["question"] for i in mine] == KARTHIK
    assert [i["id"] for i in mine] == [f"k{n:02d}" for n in range(1, 16)]


def test_assistant_ids(items):
    theirs = [i["id"] for i in items if i["author"] == "assistant"]
    assert theirs == [f"a{n:02d}" for n in range(1, 36)]


def test_every_kind_present_and_valid(items):
    assert {i["kind"] for i in items} == KINDS


def test_at_least_ten_unanswerable(items):
    assert sum(1 for i in items if i["expect"]["not_found"]) >= 10


def test_answerable_regulation_items_have_facts_and_pages(items):
    for i in items:
        if i["kind"] == "regulation" and not i["expect"]["not_found"]:
            assert i["expect"]["all_of"], i["id"]
            assert i["expect"]["pages_any"], i["id"]


def test_personal_items_expect_no_records(items):
    for i in items:
        assert i["expect"]["no_records"] == (i["kind"] == "personal"), i["id"]


def test_expectation_fields_and_types(items):
    for i in items:
        e = i["expect"]
        assert set(e) == {"all_of", "none_of", "pages_any", "not_found", "no_records", "contact_any"}, i["id"]
        assert all(isinstance(g, list) and g and all(isinstance(a, str) for a in g) for g in e["all_of"]), i["id"]
        assert all(1 <= p <= 44 for p in e["pages_any"]), i["id"]


def test_obvious_opposite_answers_are_rejected(items):
    by_id = {i["id"]: i["expect"] for i in items}
    for item_id in ("k04", "a05"):
        assert "not be detained" in by_id[item_id]["none_of"]
    # "is permitted", not "permitted": the right answer says "is NOT permitted for practical".
    assert "is permitted for practical" in by_id["a08"]["none_of"]
    assert not {"cannot", "can't"} & {alt for g in by_id["a31"]["all_of"] for alt in g}


def test_contacts_exist_in_contacts_file(items):
    emails = {c.email for c in load_contacts(ROOT / "data" / "contacts.json")}
    for i in items:
        assert set(i["expect"]["contact_any"]) <= emails, i["id"]
