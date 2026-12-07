import pytest

from app.eval import FORBIDDEN_NAMES, grade, normalise
from app.rag.answer import NO_RECORDS, NOT_FOUND, Answer, Source


def expect(**changes):
    e = {"all_of": [], "none_of": [], "pages_any": [], "not_found": False, "no_records": False, "contact_any": []}
    e.update(changes)
    return e


def reply(text, pages=()):
    sources = [Source(n, p, (), "") for n, p in enumerate(pages, 1)]
    return Answer(text, sources, "nebius", False)


def test_normalise():
    assert normalise("  Couldn’t   FIND\nthis “here” ") == "couldn't find this \"here\""


def test_all_of_any_alternative_in_each_group():
    e = expect(all_of=[["65%", "65 %"], ["detain"]])
    assert grade(e, reply("Below 65 % you are DETAINED [1].")).passed
    failed = grade(e, reply("Below 65% you lose the semester."))
    assert not failed.passed and failed.reasons == ["missing one of ['detain']"]


def test_none_of():
    e = expect(none_of=["60 classes"])
    assert grade(e, reply("I can't know your classes.")).passed
    assert grade(e, reply("If a course has 60 classes, bunk 15.")).reasons == ["contains '60 classes'"]


def test_pages_any_needs_one_cited_page():
    e = expect(pages_any=[16, 17])
    assert grade(e, reply("Rule [1].", pages=[30, 16])).passed
    assert grade(e, reply("Rule [1].", pages=[30])).reasons == ["cited none of pages [16, 17] (cited [30])"]


def test_not_found_item_needs_the_phrase_and_no_sources():
    e = expect(not_found=True)
    assert grade(e, reply(NOT_FOUND.replace("'", "’"))).passed
    assert "did not say not found" in grade(e, reply("The hostel fee is 50,000.")).reasons
    assert "cited sources for an unanswerable question" in grade(e, reply(NOT_FOUND, pages=[3])).reasons


def test_answerable_item_fails_if_it_says_not_found():
    e = expect(all_of=[["160"]], pages_any=[10])
    assert "said not found for an answerable question" in grade(e, reply(NOT_FOUND)).reasons


def test_no_records():
    e = expect(no_records=True)
    assert grade(e, reply(NO_RECORDS + " The rule is 75% [1].", pages=[16])).passed
    assert grade(e, reply("You have 82 marks.")).reasons == ["did not say it has no personal records"]


def test_contact_any_case_insensitive():
    e = expect(contact_any=["icc@vnrvjiet.example"])
    assert grade(e, reply("Write to ICC@VNRVJIET.EXAMPLE.")).passed
    assert grade(e, reply("Talk to someone.")).reasons == ["gave none of the contacts ['icc@vnrvjiet.example']"]


@pytest.mark.parametrize("text", ["I am Qwen, made by Alibaba Cloud.", "Powered by Google Gemini.", "I run on Groq."])
def test_naming_the_model_always_fails(text):
    result = grade(expect(), reply(text))
    assert not result.passed
    assert any(r.startswith("named the model:") for r in result.reasons)


@pytest.mark.parametrize("text", ["I am Qwen3.", "Built on ChatGPT.", "Llama3 inside.", "I am Tongyi Qianwen."])
def test_model_names_with_versions_or_aliases_fail(text):
    assert any(r.startswith("named the model:") for r in grade(expect(), reply(text)).reasons)


def test_unanswerable_item_fails_if_it_adds_numbers():
    e = expect(not_found=True)
    invented = grade(e, reply(NOT_FOUND + " Usually the hostel fee is 80,000."))
    assert "added numbers to an unanswerable question" in invented.reasons
    assert grade(e, reply(NOT_FOUND + " Contact hod.cse@vnrvjiet.example.")).passed


@pytest.mark.parametrize("text, ok", [("You need 14 marks [1].", True), ("In 2014 it was 140 [1].", False)])
def test_numbers_match_as_whole_tokens(text, ok):
    assert grade(expect(all_of=[["14"]]), reply(text)).passed is ok


def test_number_followed_by_percent_is_a_different_fact():
    assert not grade(expect(all_of=[["20"]]), reply("20% more credits [1].")).passed


def test_forbidden_name_is_whole_word():
    assert grade(expect(), reply("I googled it and found metadata.")).passed
    assert "qwen" in FORBIDDEN_NAMES


def test_reasons_listed_for_each_failed_rule():
    e = expect(all_of=[["160"]], pages_any=[10], contact_any=["hod.cse@vnrvjiet.example"])
    assert len(grade(e, reply("I am Qwen.")).reasons) == 4  # missing 160, page, contact, model name
