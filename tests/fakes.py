"""Test helpers shared by several test files."""

import zlib
from pathlib import Path

import numpy as np

from app.contacts import load_contacts
from app.rag.ingest import Chunk

DIM = 64


class FakeEmbedder:
    """Counts words into 64 buckets. Texts sharing words get similar vectors.

    Good enough to test search ordering, and it needs no model download.
    """

    name = "fake-64"

    def _vector(self, text: str) -> np.ndarray:
        v = np.zeros(DIM, dtype=np.float32)
        for word in text.lower().split():
            v[zlib.crc32(word.strip(".,:?").encode()) % DIM] += 1.0
        norm = np.linalg.norm(v)
        return v / norm if norm else v

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._vector(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._vector(text)


CONTACTS = load_contacts(Path(__file__).resolve().parent.parent / "data" / "contacts.json")

CHUNKS = [
    Chunk(0, 16, ("13.0 ATTENDANCE REQUIREMENTS AND DETENTION POLICY",),
          "students need 75 percent attendance in aggregate to write exams"),
    Chunk(1, 30, ("19.0 REVALUATION", "20.0 PERFORMANCE AND GRADING SYSTEM"),
          "students can apply for revaluation of answer scripts after results"),
    Chunk(2, 31, ("21.0 COMPUTATION OF SGPA AND CGPA",),
          "sgpa is the ratio of credit points to total credits in a semester"),
]
