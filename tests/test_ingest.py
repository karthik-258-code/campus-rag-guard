from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.rag.ingest import Chunk, chunk_pages, extract_pages, sha256_file


def words(start: int, end: int) -> str:
    """'w0 w1 w2 ...' so tests can see exactly which words landed where."""
    return " ".join(f"w{i}" for i in range(start, end))


def test_short_page_is_one_chunk():
    chunks = chunk_pages([(1, "only a few words here")])
    assert chunks == [Chunk(id=0, page=1, sections=(), text="only a few words here")]


def test_overlap_repeats_last_words():
    chunks = chunk_pages([(1, words(0, 250))], size_words=200, overlap_words=40)
    assert len(chunks) == 2
    assert chunks[0].text == words(0, 200)
    assert chunks[1].text == words(160, 250)  # starts 40 words before chunk 1 ended


def test_chunks_never_cross_pages_and_keep_page_number():
    chunks = chunk_pages([(1, words(0, 10)), (2, words(10, 20))])
    assert [(c.page, c.text) for c in chunks] == [(1, words(0, 10)), (2, words(10, 20))]


# Heading lines below are copied from the real R22 PDF.
@pytest.mark.parametrize(
    "line, section",
    [
        ("13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY:", "13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY"),
        ("16.11     Value Added Courses:", "16.11 Value Added Courses"),
        ("24.1 Award of B.Tech. Degree:", "24.1 Award of B.Tech. Degree"),
        ("9.0 B.TECH. PROGRAMME STRUCTURE:", "9.0 B.TECH. PROGRAMME STRUCTURE"),
    ],
)
def test_real_headings_are_found(line, section):
    page = f"{line}\nSome rule text follows here."
    assert chunk_pages([(5, page)])[0].sections == (section,)


@pytest.mark.parametrize(
    "line",
    [
        "14 Mechanical Engineering",  # table row: number without a dotted part
        "1 Choose electives from a wide range of elective courses offered by the",  # list item
        "20.0.",  # cross-reference, no title
        "13.0 of these regulations, the credit conditions to be fulfilled by a Lateral",  # lowercase: a sentence
        "5.1 The student shall attend all classes.",  # ends with a full stop: a sentence
        "13.1 A student shall be eligible to write the",  # sentence wrapped onto the next line
    ],
)
def test_non_headings_are_ignored(line):
    assert chunk_pages([(5, f"{line}\nMore text.")])[0].sections == ()


def test_section_carries_across_pages():
    pages = [
        (16, "13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY:\nStudents must attend."),
        (17, "This page continues the same rule."),
    ]
    assert chunk_pages(pages)[1].sections == ("13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY",)

def test_chunk_lists_every_heading_inside_it():
    # Shaped like real page 30: a short section, then the next one starts.
    page = "19.0 REVALUATION:\n" + words(0, 40) + "\n20.0 PERFORMANCE AND GRADING SYSTEM:\n" + words(40, 300)
    chunks = chunk_pages([(30, page)], size_words=200, overlap_words=40)
    assert chunks[0].sections == ("19.0 REVALUATION", "20.0 PERFORMANCE AND GRADING SYSTEM")
    assert chunks[1].sections == ("20.0 PERFORMANCE AND GRADING SYSTEM",)


def test_three_headings_in_one_chunk_are_all_kept():
    page = "1.0 ONE:\nshort\n2.0 TWO:\nshort\n3.0 THREE:\nshort"
    assert chunk_pages([(1, page)])[0].sections == ("1.0 ONE", "2.0 TWO", "3.0 THREE")


def test_heading_after_chunk_end_is_not_listed():
    page = words(0, 250) + "\n9.0 LATER:\nmore"
    chunks = chunk_pages([(1, page)], size_words=200, overlap_words=40)
    assert chunks[0].sections == ()
    assert chunks[1].sections == ("9.0 LATER",)


def test_page_number_line_is_dropped_so_top_heading_counts():
    # Exactly how real R22 page 30 starts: blank lines, its page number, a heading.
    chunks = chunk_pages([(30, " \n \n \n30 \n19.0 REVALUATION: \nStudents may apply.")])
    assert chunks[0].sections == ("19.0 REVALUATION",)
    assert not chunks[0].text.startswith("30")


def test_other_numbers_on_first_line_are_kept():
    chunks = chunk_pages([(30, "75 percent attendance\nmore")])
    assert chunks[0].text.startswith("75 percent")


def test_empty_page_gives_no_chunk():
    chunks = chunk_pages([(1, "   \n  "), (2, "real text")])
    assert [c.page for c in chunks] == [2]


def test_ids_are_sequential_across_pages():
    chunks = chunk_pages([(1, words(0, 250)), (2, words(0, 5))], size_words=200, overlap_words=40)
    assert [c.id for c in chunks] == [0, 1, 2]


@pytest.mark.parametrize("size, overlap", [(200, 200), (200, 250), (0, 0), (200, -1)])
def test_bad_size_or_overlap_raises(size, overlap):
    with pytest.raises(ValueError):
        chunk_pages([(1, "text")], size_words=size, overlap_words=overlap)


def test_extract_pages_numbers_from_one(tmp_path: Path):
    pdf = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    with open(pdf, "wb") as f:
        writer.write(f)
    assert [page for page, _ in extract_pages(pdf)] == [1, 2]


def test_sha256_file(tmp_path: Path):
    f = tmp_path / "abc.txt"
    f.write_bytes(b"abc")
    assert sha256_file(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
