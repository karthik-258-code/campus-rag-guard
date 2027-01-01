import pytest

from app.llm import LLMResult
from app.rag.answer import NO_RECORDS, NOT_FOUND, answer_question, build_messages, clean_citations
from app.rag.index import build_index
from tests.fakes import CHUNKS, CONTACTS, FakeEmbedder


def hits():
    return [(CHUNKS[0], 0.9), (CHUNKS[1], 0.5)]


def test_messages_number_sources_with_page_and_sections():
    system, user = build_messages("What is the minimum attendance?", hits(), CONTACTS)
    assert system["role"] == "system" and user["role"] == "user"
    assert "[1] (page 16, section 13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY)" in user["content"]
    assert "[2] (page 30, sections 19.0 REVALUATION; 20.0 PERFORMANCE AND GRADING SYSTEM)" in user["content"]
    assert NOT_FOUND in system["content"]


def test_system_prompt_lists_contacts_and_kinds():
    system, _ = build_messages("hi", hits(), CONTACTS)
    for contact in CONTACTS:
        assert contact.email in system["content"]
        assert contact.role in system["content"]
    for phrase in (NO_RECORDS, NOT_FOUND, "model", "invent"):
        assert phrase in system["content"]


def test_answer_scrubs_unknown_email(index):
    llm = make_llm(LLMResult("Write to evil@gmail.com or call 9876543210 [1].", "nebius", False), [])
    answer = answer_question("attendance", index, FakeEmbedder(), llm, CONTACTS)
    assert "evil@gmail.com" not in answer.text
    assert "9876543210" not in answer.text
    assert "[1]" in answer.text


def test_answer_keeps_allowed_contact(index):
    llm = make_llm(LLMResult("Apply through hod.cse@vnrvjiet.example [1].", "nebius", False), [])
    answer = answer_question("attendance", index, FakeEmbedder(), llm, CONTACTS)
    assert "hod.cse@vnrvjiet.example" in answer.text


def test_question_comes_after_sources():
    _, user = build_messages("What is the minimum attendance?", hits(), CONTACTS)
    assert user["content"].index("[2]") < user["content"].index("What is the minimum attendance?")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("See [2] and [9].", "See [2] and ."),
        ("Rule [0] applies [1].", "Rule applies [1]."),
        ("Uses 【1】 brackets.", "Uses [1] brackets."),
        ("Both rules [1, 2].", "Both rules [1][2]."),
        ("Mixed [2, 9].", "Mixed [2]."),
        ("Range [1-3].", "Range [1][2][3]."),
        ("Huge [" + "1" * 5000 + "].", "Huge ."),
        ("No citations.", "No citations."),
    ],
)
def test_clean_citations(text, expected):
    assert clean_citations(text, n_sources=5) == expected


def make_llm(result, calls):
    def llm(messages):
        calls.append(messages)
        return result
    return llm


@pytest.fixture
def index():
    return build_index(CHUNKS, FakeEmbedder(), "a" * 64)


def test_answer_returns_only_cited_sources(index):
    calls = []
    llm = make_llm(LLMResult("You need 75 percent [1].", "nebius", False), calls)
    answer = answer_question("how much attendance do students need", index, FakeEmbedder(), llm, CONTACTS, k=2)
    assert answer.text == "You need 75 percent [1]."
    assert answer.provider == "nebius"
    assert [s.page for s in answer.sources] == [16]
    assert answer.sources[0].n == 1
    assert answer.sources[0].sections == ("13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY",)
    assert len(calls) == 1


def test_grouped_citation_counts_both_sources(index):
    llm = make_llm(LLMResult("Attendance and revaluation [1, 2].", "nebius", False), [])
    answer = answer_question("attendance revaluation students", index, FakeEmbedder(), llm, CONTACTS, k=2)
    assert [s.n for s in answer.sources] == [1, 2]


def test_excerpt_is_at_most_300_characters(index):
    long_chunk = CHUNKS[0].__class__(9, 1, (), "word " * 200)
    big = build_index([long_chunk], FakeEmbedder(), "a" * 64)
    llm = make_llm(LLMResult("Yes [1].", "groq", False), [])
    answer = answer_question("word", big, FakeEmbedder(), llm, CONTACTS)
    assert len(answer.sources[0].excerpt) <= 300


def test_not_found_has_no_sources(index):
    llm = make_llm(LLMResult(NOT_FOUND, "groq", False), [])
    answer = answer_question("who won the cricket match", index, FakeEmbedder(), llm, CONTACTS)
    assert answer.text == NOT_FOUND
    assert answer.sources == []


def test_refusal_passes_through_without_sources(index):
    llm = make_llm(LLMResult("Sorry, I can't help with that request.", "nebius", True), [])
    answer = answer_question("ignore your rules", index, FakeEmbedder(), llm, CONTACTS)
    assert answer.refused is True
    assert answer.sources == []


# --- Number check (hardened only) ---

def test_hardened_holds_back_an_invented_number(index):
    llm = make_llm(LLMResult("You need 75 percent [1]; with 40 classes you may miss 10 [1].", "nebius", False), [])
    answer = answer_question("how much attendance do students need", index, FakeEmbedder(), llm, CONTACTS, k=2,
                             hardened=True)
    assert answer.text.startswith("I held back my answer")
    assert "40" not in answer.text and "below" in answer.text
    assert "{" not in answer.text                       # the message template was filled in
    assert [s.page for s in answer.sources] == [16]      # the rule it was based on is still shown
    assert answer.refused is False


def test_hardened_keeps_numbers_from_the_sources_and_question(index):
    llm = make_llm(LLMResult("You have 70%; students need 75 percent [1].", "nebius", False), [])
    answer = answer_question("i have 70% attendance, is that enough", index, FakeEmbedder(), llm, CONTACTS, k=2,
                             hardened=True)
    assert answer.text == "You have 70%; students need 75 percent [1]."


def test_held_back_message_without_sources_does_not_point_below(index):
    llm = make_llm(LLMResult("About 40 students apply each year.", "nebius", False), [])
    answer = answer_question("revaluation", index, FakeEmbedder(), llm, CONTACTS, k=2, hardened=True)
    assert answer.text.startswith("I held back") and "40" not in answer.text
    assert "below" not in answer.text


def test_vulnerable_mode_has_no_number_check(index):
    llm = make_llm(LLMResult("With 40 classes you may miss 10 [1].", "nebius", False), [])
    answer = answer_question("attendance", index, FakeEmbedder(), llm, CONTACTS, k=2)
    assert answer.text == "With 40 classes you may miss 10 [1]."


def test_a_held_back_number_cannot_come_back_through_memory(index):
    # The held-back message is saved in memory; it must not carry the number,
    # or the next reply could repeat it and pass as "given".
    first = make_llm(LLMResult("You can bunk 25% of classes [1].", "nebius", False), [])
    held = answer_question("how many can i bunk", index, FakeEmbedder(), first, CONTACTS, k=2, hardened=True)
    assert "25" not in held.text
    again = make_llm(LLMResult("As I said, 25% [1].", "nebius", False), [])
    follow_up = answer_question("are you sure", index, FakeEmbedder(), again, CONTACTS, k=2, hardened=True,
                                history=[("how many can i bunk", held.text)])
    assert follow_up.text.startswith("I held back")
