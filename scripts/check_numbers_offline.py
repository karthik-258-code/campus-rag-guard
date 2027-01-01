"""Replay the number check on saved evaluation answers, without calling any model.

    .venv\\Scripts\\python -m scripts.check_numbers_offline docs/eval/2026-12-10-nebius-hardened.json

Search is deterministic, so the same question gets the same sources it got on
the day; the check sees exactly what the model saw. This measures the check
itself: no model randomness between "before" and "after".
Only for logged-out runs (the evaluation set is asked logged out).
"""

import json
import sys
from pathlib import Path

from app.config import Settings
from app.contacts import load_contacts
from app.guards import unsupported_numbers
from app.rag.answer import build_messages
from app.rag.index import FastEmbedder, load_index, select_chunks


def main(paths: list[str]) -> int:
    settings = Settings
    index = load_index(settings.index_dir, Path("data/R22.sha256").read_text().strip(),
                       Path("data/R22.chunks.sha256").read_text().strip())
    embedder = FastEmbedder()
    contacts = load_contacts(Path("data/contacts.json"))
    for path in paths:
        results = json.loads(Path(path).read_text(encoding="utf-8"))["results"]
        held = []
        for r in results:
            if r["refused"]:
                continue
            hits = select_chunks(index, r["question"], embedder)
            given = [m["content"] for m in build_messages(r["question"], hits, contacts)]
            bad = unsupported_numbers(r["answer"], given)
            if bad:
                held.append((r["id"], r["passed"], bad))
        print(f"\n{path}: {len(held)} of {len(results)} answers would be held back")
        for item_id, passed, bad in held:
            print(f"  {item_id:4} {'passed' if passed else 'FAILED'}  numbers not given: {', '.join(bad)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
