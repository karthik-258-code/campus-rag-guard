"""Turns the regulations PDF into small, citable chunks of text."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

# Headings in the R22 PDF look like
#   "13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY:"
#   "24.1 Award of B.Tech. Degree:"
# a dotted number ("13.0", "16.11"), spaces, then a title starting with a capital.
# Plain numbers like "14 Mechanical Engineering" are table rows or list items.
HEADING = re.compile(r"^\s*(\d+\.\d+)\s+([A-Z].{2,85}?)\s*$")


def _heading_label(line: str) -> str | None:
    """Return "13.0 ATTENDANCE ..." if `line` is a section heading, else None.

    The title must end with ":" or be all capitals (a heading that wraps onto a
    second line has no ":"). A wrapped sentence such as
    "13.1 A student shall be eligible to write the" is neither, so it's skipped.
    """
    match = HEADING.match(line)
    if not match:
        return None
    number, title = match.group(1), match.group(2)
    if title.endswith(":"):
        title = title[:-1]
    elif title != title.upper():
        return None
    return f"{number} {' '.join(title.split())}"


@dataclass(frozen=True)
class Chunk:
    id: int
    page: int
    sections: tuple[str, ...]  # every section this chunk's text belongs to, in order
    text: str


def extract_pages(pdf_path: Path) -> list[tuple[int, str]]:
    """Return (page number starting at 1, text) for every page."""
    reader = PdfReader(pdf_path)
    return [(number, page.extract_text() or "") for number, page in enumerate(reader.pages, 1)]


def chunk_pages(
    pages: list[tuple[int, str]],
    size_words: int = 200,
    overlap_words: int = 40,
) -> list[Chunk]:
    """Split each page into chunks of `size_words` words that overlap by `overlap_words`.

    A chunk never crosses a page, so every chunk has exactly one page to cite.
    Its sections are the heading in effect where the chunk starts, plus every
    heading that appears inside the chunk, so no heading is ever skipped.
    """
    if size_words <= 0 or overlap_words < 0 or overlap_words >= size_words:
        raise ValueError("Need size_words > 0 and 0 <= overlap_words < size_words")
    step = size_words - overlap_words

    chunks: list[Chunk] = []
    section = ""  # carried from page to page until a new heading appears
    for page_number, text in pages:
        page_words: list[str] = []
        headings: list[tuple[int, str]] = []  # (index of the heading's first word, label)
        lines = [line for line in text.splitlines() if line.strip()]
        # Every R22 page starts with its own page number on a line by itself.
        # Drop it so a heading at the top of the page counts from word 0.
        if lines and lines[0].strip() == str(page_number):
            lines = lines[1:]
        for line in lines:
            label = _heading_label(line)
            if label:
                headings.append((len(page_words), label))
            page_words.extend(line.split())

        start = 0
        while start < len(page_words):
            end = start + size_words
            for index, label in headings:
                if index <= start:
                    section = label
            # The section in effect at the first word, then any that begin inside.
            sections = [section] if section else []
            for index, label in headings:
                if start < index < end and label not in sections:
                    sections.append(label)
            chunk_text = " ".join(page_words[start:end])
            chunks.append(
                Chunk(id=len(chunks), page=page_number, sections=tuple(sections), text=chunk_text)
            )
            if start + size_words >= len(page_words):
                break
            start += step

        # Headings later on this page still apply to the next page.
        if headings:
            section = headings[-1][1]
    return chunks


def sha256_file(path: Path) -> str:
    """Fingerprint of a file. Any change to the file gives a different value."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()
