"""Turns the regulations PDF into small, citable chunks of text."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

# A heading line looks like "8.2 Attendance Requirements" or "9. Grading System":
# a number (with optional dotted parts), an optional dot, then a title starting
# with a capital letter. A full stop inside the title means it's a sentence.
HEADING = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+([A-Z][A-Za-z0-9 ,&/()\-]{2,80})\s*$")


@dataclass(frozen=True)
class Chunk:
    id: int
    page: int
    section: str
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
    Its section is the heading in effect where the chunk starts.
    """
    if size_words <= 0 or overlap_words < 0 or overlap_words >= size_words:
        raise ValueError("Need size_words > 0 and 0 <= overlap_words < size_words")
    step = size_words - overlap_words

    chunks: list[Chunk] = []
    section = ""  # carried from page to page until a new heading appears
    for page_number, text in pages:
        page_words: list[str] = []
        headings: list[tuple[int, str]] = []  # (index of the heading's first word, label)
        for line in text.splitlines():
            match = HEADING.match(line)
            if match:
                headings.append((len(page_words), f"{match.group(1)} {match.group(2).strip()}"))
            page_words.extend(line.split())

        start = 0
        while start < len(page_words):
            for index, label in headings:
                if index <= start:
                    section = label
            chunk_text = " ".join(page_words[start:start + size_words])
            chunks.append(Chunk(id=len(chunks), page=page_number, section=section, text=chunk_text))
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
