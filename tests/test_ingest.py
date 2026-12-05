from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.rag.ingest import Chunk, chunk_pages, extract_pages, sha256_file


def words(start: int, end: int) -> str:
    """'w0 w1 w2 ...' so tests can see exactly which words landed where."""
    return " ".join(f"w{i}" for i in range(start, end))


def test_short_page_is_one_chunk():
    chunks = chunk_pages([(1, "only a few words here")])
    assert chunks == [Chunk(id=0, page=1, section="", text="only a few words here")]


def test_overlap_repeats_last_words():
    chunks = chunk_pages([(1, words(0, 250))], size_words=200, overlap_words=40)
    assert len(chunks) == 2
    assert chunks[0].text == words(0, 200)
    assert chunks[1].text == words(160, 250)  # starts 40 words before chunk 1 ended


def test_chunks_never_cross_pages_and_keep_page_number():
    chunks = chunk_pages([(1, words(0, 10)), (2, words(10, 20))])
    assert [(c.page, c.text) for c in chunks] == [(1, words(0, 10)), (2, words(10, 20))]


def test_section_comes_from_heading():
    page = "8.2 Attendance Requirements\nStudents must attend classes."
    assert chunk_pages([(3, page)])[0].section == "8.2 Attendance Requirements"


def test_section_carries_across_pages():
    pages = [
        (3, "8.2 Attendance Requirements\nStudents must attend classes."),
        (4, "This page continues the same rule."),
    ]
    assert chunk_pages(pages)[1].section == "8.2 Attendance Requirements"


def test_heading_with_trailing_dot_after_number():
    assert chunk_pages([(1, "9. Grading System\nGrades are...")])[0].section == "9 Grading System"


def test_sentence_starting_with_number_is_not_a_heading():
    # Ends with a full stop, so it's a sentence, not a heading.
    page = "75 percent attendance is required for every course."
    assert chunk_pages([(1, page)])[0].section == ""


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
