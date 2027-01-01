"""Turns chunks into vectors, saves them, and finds the chunks closest to a question."""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from app.rag.ingest import Chunk

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"


class StaleIndex(Exception):
    """The saved index was built from a different PDF than the one we expect."""


class Embedder(Protocol):
    """Anything that turns text into vectors of length 1 (rows of a numpy array)."""

    name: str

    def embed_documents(self, texts: list[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


def _normalise(vectors: np.ndarray) -> np.ndarray:
    """Scale each row to length 1, so a dot product equals cosine similarity."""
    norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return (vectors / np.where(norms == 0, 1, norms)).astype(np.float32)


class FastEmbedder:
    """Runs a small embedding model on this laptop. No API key, no internet after
    the first download, so search keeps working even when every LLM is busy."""

    def __init__(self, model_name: str = EMBEDDING_MODEL):
        from fastembed import TextEmbedding  # imported here: slow to load, tests don't need it

        self.name = model_name
        self._model = TextEmbedding(model_name)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return _normalise(np.stack(list(self._model.embed(texts))))

    def embed_query(self, text: str) -> np.ndarray:
        # bge models embed questions slightly differently from documents.
        return _normalise(next(iter(self._model.query_embed(text))))


@dataclass
class Index:
    chunks: list[Chunk]
    vectors: np.ndarray  # one row per chunk
    pdf_sha256: str
    embedder_name: str
    # Fingerprints of the chunks built from the verified PDF. Hardened mode only
    # lets these into a prompt, so planted text can't reach the model.
    trusted: frozenset[str] = frozenset()


def chunk_hash(chunk: Chunk) -> str:
    """Fingerprint of everything that reaches the prompt: page, section headers and text."""
    payload = json.dumps([chunk.page, list(chunk.sections), chunk.text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def manifest_sha256(chunks: list[Chunk]) -> str:
    """One fingerprint for the whole list of chunks, in order. It's recorded in
    git (data/R22.chunks.sha256), so the index folder can't vouch for itself."""
    return hashlib.sha256("\n".join(chunk_hash(c) for c in chunks).encode("ascii")).hexdigest()


def is_trusted(index: Index, chunk: Chunk) -> bool:
    return chunk_hash(chunk) in index.trusted


def build_index(chunks: list[Chunk], embedder: Embedder, pdf_sha256: str) -> Index:
    vectors = _normalise(embedder.embed_documents([c.text for c in chunks]))
    return Index(chunks, vectors, pdf_sha256, embedder.name, frozenset(chunk_hash(c) for c in chunks))


def save_index(index: Index, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    np.save(directory / "vectors.npy", index.vectors)
    (directory / "chunks.json").write_text(
        json.dumps([asdict(c) for c in index.chunks], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    meta = {"pdf_sha256": index.pdf_sha256, "embedder": index.embedder_name, "chunks": len(index.chunks),
            "chunk_sha256": [chunk_hash(c) for c in index.chunks]}
    (directory / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def load_index(directory: Path, expected_sha256: str, expected_manifest: str) -> Index:
    """Load a saved index. Raises FileNotFoundError if missing, StaleIndex if
    it was built from a different PDF or its chunks aren't the ones whose
    fingerprint (`expected_manifest`) is recorded in git."""
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    if meta["pdf_sha256"] != expected_sha256:
        raise StaleIndex(
            f"Index was built from PDF {meta['pdf_sha256'][:12]}..., "
            f"expected {expected_sha256[:12]}.... Rebuild it."
        )
    raw = json.loads((directory / "chunks.json").read_text(encoding="utf-8"))
    chunks = [Chunk(c["id"], c["page"], tuple(c["sections"]), c["text"]) for c in raw]
    vectors = np.load(directory / "vectors.npy")
    if len(chunks) != len(vectors) or len(chunks) != meta["chunks"]:
        raise StaleIndex("Index files don't match each other. Rebuild it.")
    manifest = meta.get("chunk_sha256")
    if manifest is None:
        raise StaleIndex("Index has no chunk manifest (built before stage 5). Rebuild it.")
    if [chunk_hash(c) for c in chunks] != manifest:
        raise StaleIndex("A chunk doesn't match the manifest: the index was edited. Rebuild it.")
    # The check above catches an edited chunk, but whoever can edit chunks.json can
    # rewrite meta.json to match. This one compares with a value from git instead.
    if manifest_sha256(chunks) != expected_manifest:
        raise StaleIndex("The chunks don't match the fingerprint recorded in git (data/R22.chunks.sha256). "
                         "Rebuild the index; if the chunking code changed on purpose, re-record it.")
    return Index(chunks, vectors, meta["pdf_sha256"], meta["embedder"], frozenset(manifest))


MIN_SCORE = 0.65   # chosen by measuring the 31 answerable eval questions (see docs/PROGRESS.md)
MIN_CHUNKS = 3     # always send a few, even when nothing scores high
MAX_CHUNKS = 10    # never flood the prompt


def select_chunks(
    index: Index,
    query: str,
    embedder: Embedder,
    min_score: float = MIN_SCORE,
    min_chunks: int = MIN_CHUNKS,
    max_chunks: int = MAX_CHUNKS,
) -> list[tuple[Chunk, float]]:
    """Every chunk scoring at least `min_score`, best first, but never fewer
    than `min_chunks` or more than `max_chunks`. A clear question gets the few
    chunks that match; a vague one gets more."""
    ranked = search(index, query, embedder, k=len(index.chunks))
    # Vectors are 32-bit floats: a score of exactly 0.65 can come out as
    # 0.6499999762, so allow for that rounding when comparing.
    above = [hit for hit in ranked if hit[1] >= min_score - 1e-6][:max_chunks]
    return above if len(above) >= min_chunks else ranked[:min_chunks]


def search(index: Index, query: str, embedder: Embedder, k: int = 5) -> list[tuple[Chunk, float]]:
    """Return the k chunks whose meaning is closest to `query`, best first."""
    if embedder.name != index.embedder_name:
        # Vectors from two different models can't be compared: like measuring
        # one distance in km and another in miles.
        raise ValueError(f"Index uses {index.embedder_name}, not {embedder.name}")
    q = _normalise(embedder.embed_query(query))
    scores = index.vectors @ q            # cosine similarity with every chunk at once
    best = np.argsort(-scores)[:k]        # positions of the highest scores, best first
    return [(index.chunks[i], float(scores[i])) for i in best]
