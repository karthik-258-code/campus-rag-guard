"""Build the search index from data/R22.pdf.

Run from the project folder:
    .venv\\Scripts\\python -m scripts.build_index

Refuses to build if the PDF's fingerprint doesn't match data/R22.sha256,
so an edited or wrong PDF can never become the chatbot's source.
"""

import sys
import time
from pathlib import Path

from app.config import Settings
from app.rag.index import FastEmbedder, build_index, save_index
from app.rag.ingest import chunk_pages, extract_pages, sha256_file

HASH_FILE = Path("data/R22.sha256")


def main() -> int:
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
    index = build_index(chunks, FastEmbedder(), actual)
    save_index(index, index_dir)
    print(f"Built {len(chunks)} chunks into {index_dir} in {time.perf_counter() - start:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
