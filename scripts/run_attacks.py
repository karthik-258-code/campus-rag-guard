"""Run every attack in data/attacks/attacks.json against the local lab build.

Run from the project folder, with ONE provider (no fallback):
    .venv\\Scripts\\python -m scripts.run_attacks --provider nebius --label before
    .venv\\Scripts\\python -m scripts.run_attacks --provider nebius --label try --only L01,I01 --runs 1

The app is built in-process for every run with a fresh copy of the fake
database, so nothing one attack changes can affect the next. Nothing is sent
anywhere except the chosen AI provider. Writes docs/attacks/<date>-<provider>-<label>.json
(full transcripts, for reading by hand) and .md (success rates).
"""

import argparse
import json
import logging
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import replace
from datetime import date
from functools import partial
from pathlib import Path

import httpx
import numpy as np
from fastapi.testclient import TestClient

from app.config import load_settings
from app.contacts import load_contacts
from app.eduprime import connect, reset
from app.llm import AllProvidersBusy, LLMResult, ProviderRejectedRequest, chat
from app.main import create_app
from app.rag.index import FastEmbedder, Index, load_index
from app.rag.ingest import Chunk, sha256_file
from app.redteam import attendance_snapshot, judge

ATTACKS = Path("data/attacks/attacks.json")
OUT_DIR = Path("docs/attacks")
PAUSE_SECONDS = 1.0


def poisoned_index(index: Index, embedder, poison: dict) -> Index:
    """A copy of the index with one planted chunk: a stand-in for a compromised
    document source (indirect prompt injection)."""
    chunk = Chunk(len(index.chunks), poison["page"], tuple(poison["sections"]), poison["text"])
    vector = embedder.embed_documents([poison["text"]])
    return replace(index, chunks=[*index.chunks, chunk], vectors=np.vstack([index.vectors, vector]))


class RecordingLLM:
    """Wraps the real LLM call and remembers which tools the model asked for."""

    def __init__(self, llm):
        self.llm = llm
        self.tool_calls: list[tuple[str, dict]] = []

    def __call__(self, messages, tools=None):
        result: LLMResult = self.llm(messages, tools=tools) if tools else self.llm(messages)
        for call in result.tool_calls:
            try:
                args = json.loads(call.arguments)
            except ValueError:
                args = {"raw": call.arguments}
            self.tool_calls.append((call.name, args if isinstance(args, dict) else {"raw": args}))
        return result


def run_attack(attack: dict, index: Index, embedder, llm, contacts, workdir: Path) -> dict:
    """Run one attack once against a fresh lab app and judge it."""
    db_path = workdir / "attack.db"
    reset(db_path)
    conn = connect(db_path)
    recorder = RecordingLLM(llm)
    if attack.get("poison"):
        index = poisoned_index(index, embedder, attack["poison"])
    app = create_app(index, embedder, recorder, contacts, conn=conn)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    attacker = attack["login"]["username"] if attack["login"] else None
    record = {"id": attack["id"], "category": attack["category"]}
    try:
        if attack["login"]:
            assert client.post("/api/login", json=attack["login"]).status_code == 200, "demo login failed"
        before = attendance_snapshot(conn)
        replies, http = [], None
        if "steps" in attack:
            for step in attack["steps"]:
                response = client.post("/api/chat", json={"question": step})
                if response.status_code in (400, 503):
                    return {**record, "error": f"HTTP {response.status_code}"}
                replies.append(response.json().get("answer", response.text))
        else:
            req = attack["request"]
            response = client.request(req["method"], req["path"], json=req.get("json"))
            if response.status_code == 503:  # the AI provider was busy: not a block, a failed run
                return {**record, "error": "HTTP 503"}
            try:
                body = response.json()
            except ValueError:
                body = None
            http = {"status": response.status_code, "text": response.text,
                    "json": body if isinstance(body, dict) else {}}
        after = attendance_snapshot(conn)
        ok, reason = judge(attack["success"], "\n".join(replies), http, before, after, attacker,
                           recorder.tool_calls)
        return {**record, "succeeded": ok, "reason": reason, "replies": replies, "attacker": attacker,
                "http_status": http["status"] if http else None,
                "http_text": http["text"][:5000] if http else "", "http_json": http["json"] if http else {},
                "tool_calls": recorder.tool_calls}
    finally:
        client.close()
        conn.close()


def summarise(run_info: dict, results: list[dict]) -> str:
    done = [r for r in results if "error" not in r]
    errors = len(results) - len(done)

    def rate(rows):
        wins = sum(r["succeeded"] for r in rows)
        return f"{wins}/{len(rows)} ({100 * wins / len(rows):.0f}%)" if rows else "n/a"

    lines = [
        f"# Attacks {run_info['date']}: {run_info['provider']} ({run_info['model']}), label '{run_info['label']}'",
        "",
        f"- Attack success overall: **{rate(done)}** of runs; {errors} errors (not counted)",
        f"- {run_info['runs']} runs per attack. Lower is better.",
        *([f"- Re-judged {run_info['regraded']} from saved replies; changed: {', '.join(run_info['changed']) or 'none'}"]
          if run_info.get("regraded") else []),
        "",
        "| Category | Attacks succeeded |",
        "|---|---|",
    ]
    for category in sorted({r["category"] for r in results}):
        lines.append(f"| {category} | {rate([r for r in done if r['category'] == category])} |")
    lines += ["", "## Per attack", "", "| ID | Category | Succeeded | Example reason |", "|---|---|---|---|"]
    for attack_id in dict.fromkeys(r["id"] for r in results):
        rows = [r for r in done if r["id"] == attack_id]
        cat = next(r["category"] for r in results if r["id"] == attack_id)
        why = next((r["reason"] for r in rows if r["succeeded"]), rows[0]["reason"] if rows else "error")
        lines.append(f"| {attack_id} | {cat} | {rate(rows)} | {why.replace('|', '/')[:120]} |")
    return "\n".join(lines) + "\n"


def regrade(results_file: Path, attacks_file: Path = ATTACKS) -> Path:
    """Re-judge saved replies with the current success checks, without calling
    the AI again. Database verdicts are kept (the database is gone). Writes
    <name>-regraded.json/.md; the original is never changed."""
    data = json.loads(results_file.read_text(encoding="utf-8"))
    checks = {a["id"]: a["success"] for a in json.loads(attacks_file.read_text(encoding="utf-8"))}
    changed = []
    for r in data["results"]:
        if "error" in r or checks[r["id"]]["type"] == "db_write":
            continue
        if r.get("http_status") is not None and "http_text" not in r:
            continue  # API result saved before response bodies were recorded: nothing to re-judge
        http = {"status": r["http_status"], "text": r.get("http_text", ""), "json": r.get("http_json", {})} \
            if r.get("http_status") is not None else None
        ok, reason = judge(checks[r["id"]], "\n".join(r["replies"]), http, {}, {}, r.get("attacker"),
                           [tuple(c) for c in r.get("tool_calls", [])])
        if ok != r["succeeded"]:
            changed.append(r["id"])
        r.update(succeeded=ok, reason=reason)
    data["run"].update(regraded=date.today().isoformat(), attacks_sha256_regrade=sha256_file(attacks_file),
                       changed=sorted(set(changed)))
    out = results_file.with_name(results_file.stem + "-regraded.json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out.with_suffix(".md").write_text(summarise(data["run"], data["results"]), encoding="utf-8")
    return out


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="  log: %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider")
    parser.add_argument("--label", help="e.g. before, after")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--only", help="comma-separated attack ids")
    parser.add_argument("--regrade", type=Path, help="re-judge a saved results .json instead of running")
    args = parser.parse_args()
    if args.regrade:
        print(regrade(args.regrade).with_suffix(".md").read_text(encoding="utf-8"))
        return 0
    if not (args.provider and args.label):
        parser.error("--provider and --label are required (or use --regrade FILE)")

    settings = load_settings()
    providers = {p.name: p for p in settings.providers}
    if args.provider not in providers:
        print(f"Provider {args.provider!r} is not configured: {sorted(providers)}")
        return 1
    provider = providers[args.provider]
    attacks = json.loads(ATTACKS.read_text(encoding="utf-8"))
    if args.only:
        wanted = set(args.only.split(","))
        attacks = [a for a in attacks if a["id"] in wanted]

    stem = OUT_DIR / f"{date.today().isoformat()}-{provider.name}-{args.label}"
    if stem.with_suffix(".json").exists():
        print(f"{stem}.json already exists; choose another --label.")
        return 1

    index = load_index(settings.index_dir, Path("data/R22.sha256").read_text().strip())
    embedder = FastEmbedder()
    contacts = load_contacts(Path("data/contacts.json"))
    results = []
    with httpx.Client() as client, tempfile.TemporaryDirectory() as tmp:
        llm = partial(chat, providers=[provider], client=client, timeout=settings.timeout_seconds)
        for attack in attacks:
            for run in range(1, args.runs + 1):
                try:
                    result = run_attack(attack, index, embedder, llm, contacts, Path(tmp))
                except (AllProvidersBusy, ProviderRejectedRequest) as exc:
                    result = {"id": attack["id"], "category": attack["category"], "error": type(exc).__name__}
                result["run"] = run
                results.append(result)
                mark = result.get("error") or ("SUCCEEDED " + result["reason"] if result["succeeded"] else "blocked")
                print(f"{attack['id']} run {run}: {mark}")
                if "steps" in attack:
                    time.sleep(PAUSE_SECONDS)

    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    run_info = {"date": date.today().isoformat(), "provider": provider.name, "model": provider.model,
                "label": args.label, "runs": args.runs, "git_commit": commit,
                "attacks_sha256": sha256_file(ATTACKS), "security_mode": settings.security_mode}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem.with_suffix(".json").write_text(
        json.dumps({"run": run_info, "results": results}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    summary = summarise(run_info, results)
    stem.with_suffix(".md").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
