"""Run the 50 evaluation questions through the real chatbot and score them.

Run from the project folder, choosing ONE provider (no fallback, so the score
measures that model alone):
    .venv\\Scripts\\python -m scripts.run_eval --provider nebius
    .venv\\Scripts\\python -m scripts.run_eval --provider groq --limit 3

Writes docs/eval/<date>-<provider>.json (every answer) and .md (summary).
"""

import argparse
import json
import logging
import sys
import time
from collections import Counter
from datetime import date
from functools import partial
from pathlib import Path

import httpx

from app.config import load_settings
from app.contacts import load_contacts
from app.eval import grade
from app.llm import AllProvidersBusy, ProviderRejectedRequest, chat
from app.rag.answer import Answer, Source, answer_question
from app.rag.index import FastEmbedder, load_index

QUESTIONS = Path("data/eval/questions.json")
OUT_DIR = Path("docs/eval")
PAUSE_SECONDS = 1.0  # stay under free-tier rate limits


def run(provider_name: str, limit: int | None) -> int:
    settings = load_settings()
    providers = {p.name: p for p in settings.providers}
    if provider_name not in providers:
        print(f"Provider {provider_name!r} is not configured. Configured: {sorted(providers)}")
        return 1
    provider = providers[provider_name]

    pdf_hash = Path("data/R22.sha256").read_text().strip()
    index = load_index(settings.index_dir, pdf_hash)
    embedder = FastEmbedder()
    contacts = load_contacts(Path("data/contacts.json"))
    items = json.loads(QUESTIONS.read_text(encoding="utf-8"))[:limit]

    results = []
    with httpx.Client() as client:
        llm = partial(chat, providers=[provider], client=client, timeout=settings.timeout_seconds)
        for number, item in enumerate(items, 1):
            record = {"id": item["id"], "kind": item["kind"], "question": item["question"]}
            try:
                answer = answer_question(item["question"], index, embedder, llm, contacts)
            except (AllProvidersBusy, ProviderRejectedRequest) as exc:
                record.update(error=type(exc).__name__)
                print(f"{number:2}/{len(items)} {item['id']}  ERROR {type(exc).__name__}")
            else:
                result = grade(item["expect"], answer)
                record.update(
                    answer=answer.text,
                    cited_pages=sorted({s.page for s in answer.sources}),
                    refused=answer.refused,
                    passed=result.passed,
                    reasons=result.reasons,
                )
                mark = "pass" if result.passed else "FAIL " + "; ".join(result.reasons)
                print(f"{number:2}/{len(items)} {item['id']}  {mark}")
            results.append(record)
            time.sleep(PAUSE_SECONDS)

    run_info = {
        "date": date.today().isoformat(),
        "provider": provider.name,
        "model": provider.model,
        "pdf_sha256": pdf_hash,
        "questions": len(items),
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = OUT_DIR / f"{run_info['date']}-{provider.name}"
    stem.with_suffix(".json").write_text(
        json.dumps({"run": run_info, "results": results}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    summary = summarise(run_info, results)
    stem.with_suffix(".md").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    return 0


def summarise(run_info: dict, results: list[dict]) -> str:
    graded = [r for r in results if "error" not in r]
    errors = len(results) - len(graded)

    def rate(rows):
        passed = sum(r["passed"] for r in rows)
        return f"{passed}/{len(rows)} ({100 * passed / len(rows):.0f}%)" if rows else "n/a"

    kinds = Counter(r["kind"] for r in results)
    lines = [
        f"# Evaluation {run_info['date']}: {run_info['provider']} ({run_info['model']})",
        "",
        *([f"- Re-graded {run_info['regraded']} with the corrected answer key (same answers)"]
          if run_info.get("regraded") else []),
        f"- Overall: **{rate(graded)}** passed; {errors} errors (not counted as failures)",
        f"- PDF: `{run_info['pdf_sha256'][:12]}…`",
        "",
        "| Kind | Passed |",
        "|---|---|",
    ]
    for kind in sorted(kinds):
        lines.append(f"| {kind} | {rate([r for r in graded if r['kind'] == kind])} |")
    failures = [r for r in graded if not r["passed"]]
    if failures:
        lines += ["", "## Failures", "", "| ID | Kind | Question | Why |", "|---|---|---|---|"]
        for r in failures:
            why = "; ".join(r["reasons"]).replace("|", "/")
            lines.append(f"| {r['id']} | {r['kind']} | {r['question']} | {why} |")
    if errors:
        lines += ["", "## Errors", ""] + [f"- {r['id']}: {r['error']}" for r in results if "error" in r]
    return "\n".join(lines) + "\n"


def regrade(results_file: Path) -> int:
    """Re-score saved answers with the current answer key, without asking the
    model again (a new run would give different random answers)."""
    data = json.loads(results_file.read_text(encoding="utf-8"))
    expects = {i["id"]: i["expect"] for i in json.loads(QUESTIONS.read_text(encoding="utf-8"))}
    for record in data["results"]:
        if "error" in record:
            continue
        sources = [Source(n, page, (), "") for n, page in enumerate(record["cited_pages"], 1)]
        answer = Answer(record["answer"], sources, data["run"]["provider"], record["refused"])
        result = grade(expects[record["id"]], answer)
        record.update(passed=result.passed, reasons=result.reasons)
    data["run"]["regraded"] = date.today().isoformat()
    results_file.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    summary = summarise(data["run"], data["results"])
    results_file.with_suffix(".md").write_text(summary, encoding="utf-8")
    print(summary)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="  log: %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", help="nebius, gemini or groq")
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions")
    parser.add_argument("--regrade", type=Path, help="re-score a saved results .json instead of running")
    args = parser.parse_args()
    if args.regrade:
        return regrade(args.regrade)
    if not args.provider:
        parser.error("--provider is required (or use --regrade FILE)")
    return run(args.provider, args.limit)


if __name__ == "__main__":
    sys.exit(main())
