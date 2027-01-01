"""Build the search index from data/R22.pdf.

Run from the project folder:
    .venv\\Scripts\\python -m scripts.build_index

Refuses to build if the PDF's fingerprint doesn't match data/R22.sha256,
so an edited or wrong PDF can never become the chatbot's source.

Also refuses if the chunks don't match data/R22.chunks.sha256. That happens
only when the chunking code or the PDF library changed how the text is read.
If the change is on purpose, record the new fingerprint and commit it, so the
change shows up in git for review:
    .venv\\Scripts\\python -m scripts.build_index --record
"""

import sys
import time
from pathlib import Path

from app.config import Settings
from app.rag.index import FastEmbedder, build_index, manifest_sha256, save_index
from app.rag.ingest import chunk_pages, extract_pages, sha256_file

HASH_FILE = Path("data/R22.sha256")
CHUNKS_HASH_FILE = Path("data/R22.chunks.sha256")


def main(args: list[str]) -> int:
    record = args == ["--record"]
    if args and not record:
        print("Usage: python -m scripts.build_index [--record]")
        return 2
    # Only the paths are needed, so no API keys are required to build the index.
    pdf_path, index_dir = Settings.pdf_path, Settings.index_dir
    if not pdf_path.exists():
        print(f"{pdf_path} not found. Download the official R22 regulations PDF and save it there.")
        return 1

    expected = HASH_FILE.read_text().strip()
    actual = sha256_file(pdf_path)
    if actual != expected:
        print("The PDF does not match the recorded fingerprint. Refusing to build.")
        print(f"  expected {expected}")
        print(f"  got      {actual}")
        return 1

    start = time.perf_counter()
    chunks = chunk_pages(extract_pages(pdf_path))
    fingerprint = manifest_sha256(chunks)
    if record:
        CHUNKS_HASH_FILE.write_text(fingerprint + "\n", encoding="ascii")
        print(f"Recorded {fingerprint} in {CHUNKS_HASH_FILE}. Commit it.")
    elif not CHUNKS_HASH_FILE.exists() or CHUNKS_HASH_FILE.read_text().strip() != fingerprint:
        print("The chunks don't match the fingerprint recorded in git. Refusing to build.")
        print(f"  expected {CHUNKS_HASH_FILE.read_text().strip() if CHUNKS_HASH_FILE.exists() else '(no file)'}")
        print(f"  got      {fingerprint}")
        print("If you changed the chunking code on purpose, run with --record and commit the file.")
        return 1

    index = build_index(chunks, FastEmbedder(), actual)
    save_index(index, index_dir)
    print(f"Built {len(chunks)} chunks into {index_dir} in {time.perf_counter() - start:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
