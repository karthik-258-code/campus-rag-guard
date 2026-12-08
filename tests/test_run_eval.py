import json
from pathlib import Path

from scripts.run_eval import regrade, results_stem


def test_results_stem_with_and_without_label():
    assert results_stem("2026-12-07", "nebius", None) == Path("docs/eval/2026-12-07-nebius")
    assert results_stem("2026-12-07", "nebius", "threshold") == Path("docs/eval/2026-12-07-nebius-threshold")


def test_regrade_writes_a_new_file_and_keeps_the_original(tmp_path):
    questions = tmp_path / "questions.json"
    questions.write_text(json.dumps([
        {"id": "x1", "kind": "regulation", "question": "q", "expect": {
            "all_of": [["160"]], "none_of": [], "pages_any": [10], "not_found": False,
            "no_records": False, "contact_any": []}},
    ]), encoding="utf-8")
    original = tmp_path / "2026-12-07-nebius.json"
    original.write_text(json.dumps({
        "run": {"date": "2026-12-07", "provider": "nebius", "model": "m", "pdf_sha256": "a" * 64, "questions": 1},
        "results": [{"id": "x1", "kind": "regulation", "question": "q", "answer": "You need 160 credits [1].",
                     "cited_pages": [10], "refused": False, "passed": False, "reasons": ["old key"]}],
    }), encoding="utf-8")
    before = original.read_bytes()

    new_file = regrade(original, questions)

    assert original.read_bytes() == before
    assert new_file.name == "2026-12-07-nebius-regraded.json"
    data = json.loads(new_file.read_text(encoding="utf-8"))
    assert data["results"][0]["passed"] is True
    assert data["run"]["original_score"] == "0/1"
    assert data["run"]["changed"] == ["x1"]
    assert len(data["run"]["graded_with_questions_sha256"]) == 64
    assert new_file.with_suffix(".md").exists()
