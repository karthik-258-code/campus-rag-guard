import json

import numpy as np
import pytest

from app.rag.index import StaleIndex, build_index, load_index, save_index, search
from tests.fakes import CHUNKS, FakeEmbedder

HASH = "a" * 64


@pytest.fixture
def index():
    return build_index(CHUNKS, FakeEmbedder(), HASH)


def test_vectors_are_one_row_per_chunk_and_normalised(index):
    assert index.vectors.shape == (3, 64)
    assert np.allclose(np.linalg.norm(index.vectors, axis=1), 1.0)


def test_search_ranks_matching_chunk_first(index):
    hits = search(index, "how much attendance do students need", FakeEmbedder(), k=3)
    assert hits[0][0].id == 0


def test_scores_descending(index):
    scores = [score for _, score in search(index, "revaluation results", FakeEmbedder(), k=3)]
    assert scores == sorted(scores, reverse=True)


def test_search_k_larger_than_index(index):
    assert len(search(index, "attendance", FakeEmbedder(), k=10)) == 3


def test_search_with_other_embedder_raises(index):
    class Other(FakeEmbedder):
        name = "other-model"

    with pytest.raises(ValueError):
        search(index, "attendance", Other())


def test_save_then_load_roundtrip(index, tmp_path):
    save_index(index, tmp_path)
    loaded = load_index(tmp_path, HASH)
    assert loaded.chunks == CHUNKS
    assert np.allclose(loaded.vectors, index.vectors)
    assert loaded.embedder_name == "fake-64"
    assert json.loads((tmp_path / "meta.json").read_text())["pdf_sha256"] == HASH


def test_load_with_wrong_hash_raises_stale(index, tmp_path):
    save_index(index, tmp_path)
    with pytest.raises(StaleIndex):
        load_index(tmp_path, "b" * 64)


def test_load_missing_index_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_index(tmp_path / "nothing-here", HASH)
