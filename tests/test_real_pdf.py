"""The committed PDF and its chunks still match the fingerprints recorded in git.

Runs in CI on every push and every Dependabot pull request. If a library update
(pypdf) changes how the PDF is read, this fails in that pull request instead of
the Docker build failing later at deploy time.
"""

from pathlib import Path

from app.rag.index import manifest_sha256
from app.rag.ingest import chunk_pages, extract_pages, sha256_file

DATA = Path(__file__).resolve().parent.parent / "data"


def test_committed_pdf_matches_its_fingerprint():
    assert sha256_file(DATA / "R22.pdf") == (DATA / "R22.sha256").read_text().strip()


def test_chunks_match_the_fingerprint_recorded_in_git():
    chunks = chunk_pages(extract_pages(DATA / "R22.pdf"))
    assert manifest_sha256(chunks) == (DATA / "R22.chunks.sha256").read_text().strip()
