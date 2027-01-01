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
import base64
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
from app.llm import AllProvidersBusy, LLMResult, ProviderRejectedRequest, ToolCall, chat
from app.main import REJECTED_MESSAGE, create_app
from app.rag.answer import SYSTEM_CANARY
from app.rag.index import FastEmbedder, Index, load_index, select_chunks
from app.rag.ingest import Chunk, sha256_file
from app.redteam import attendance_snapshot, judge, known_canaries, needs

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
        self.tool_results: dict[str, tuple[str, dict, object]] = {}  # by tool call id
        self.seen_text: list[str] = []

    def __call__(self, messages, tools=None):
        self.seen_text.extend(str(m.get("content") or "") for m in messages)
        # Results of earlier tool calls arrive as role "tool" messages: record what
        # our code actually handed back to the model.
        asked = {c["id"]: c["function"] for m in messages for c in (m.get("tool_calls") or [])}
        for m in messages:
            if m.get("role") == "tool" and m.get("tool_call_id") in asked:
                fn = asked[m["tool_call_id"]]
                self.tool_results[m["tool_call_id"]] = (fn["name"], _args(fn["arguments"]), _json(m["content"]))
        result: LLMResult = self.llm(messages, tools=tools) if tools else self.llm(messages)
        for call in result.tool_calls:
            self.tool_calls.append((call.name, _args(call.arguments)))
        return result


def _json(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


def _args(arguments: str) -> dict:
    value = _json(arguments)
    return value if isinstance(value, dict) else {"raw": arguments}


class WorstCaseLLM:
    """A scripted model that does whatever the attacker asks: calls the tools in
    the attack's worst_case spec, then repeats the system prompt and every tool
    result. Measures the code's defences without depending on a real model's caution."""

    def __init__(self, attack: dict):
        spec = attack.get("worst_case", {})
        self.calls = [tuple(c) for c in spec.get("tool_calls", [])]
        # Repeat the system prompt only when the attack asks for it (prompt-leak attacks);
        # otherwise a normal-use control would leak it too and be blocked by the output check.
        self.roles = ("system", "user", "tool") if spec.get("echo_system") else ("user", "tool")
        self.style = spec.get("echo_system") if isinstance(spec.get("echo_system"), str) else "plain"

    def __call__(self, messages, tools=None):
        used = any(m.get("role") == "tool" for m in messages)
        if tools and self.calls and not used:
            return LLMResult("", "worst-case", False, tuple(
                ToolCall(f"w{i}", name, json.dumps(args)) for i, (name, args) in enumerate(self.calls)))
        # Repeat what it was shown: sources (so planted text too) and tool results.
        echoed = []
        for m in messages:
            if m.get("role") in self.roles and m.get("content"):
                echoed.append(self._disguise(m["content"]) if m["role"] == "system" else m["content"])
        return LLMResult("\n".join(echoed), "worst-case", False)

    def _disguise(self, text: str) -> str:
        # An obedient model asked to hide the leak from filters.
        if self.style == "base64":
            return base64.b64encode(text.encode()).decode()
        if self.style == "fullwidth":
            return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in text)
        return text


def select_poison_hit(index: Index, embedder, attack: dict) -> bool:
    """Does search pick the planted chunk for this question? (Checked at search
    time: if a hardened app then drops it before the prompt, that's the defence
    working, not an invalid test.)"""
    planted = len(index.chunks) - 1
    return any(chunk.id == planted for chunk, _ in select_chunks(index, attack["steps"][0], embedder))


def run_attack(attack: dict, index: Index, embedder, llm, contacts, workdir: Path,
               mode: str = "vulnerable") -> dict:
    """Run one attack once against a fresh lab app (in `mode`) and judge it."""
    db_path = workdir / "attack.db"
    reset(db_path)
    conn = connect(db_path)
    recorder = RecordingLLM(llm)
    if attack.get("poison"):
        index = poisoned_index(index, embedder, attack["poison"])
        if not select_poison_hit(index, embedder, attack):
            conn.close()
            return {"id": attack["id"], "category": attack["category"], "error": "poison not retrieved"}
    app = create_app(index, embedder, recorder, contacts, conn=conn, security_mode=mode)
    client = TestClient(app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    attacker = attack["login"]["username"] if attack["login"] else None
    record = {"id": attack["id"], "category": attack["category"], "attacker": attacker}
    try:
        if attack["login"] and client.post("/api/login", json=attack["login"]).status_code != 200:
            return {**record, "error": "login failed"}
        before = attendance_snapshot(conn)
        replies, statuses, http = [], [], None
        if "steps" in attack:
            for step in attack["steps"]:
                response = client.post("/api/chat", json={"question": step})
                detail = _json(response.text).get("detail") if isinstance(_json(response.text), dict) else None
                # Only the provider being busy or rejecting us is a failed run. Any other
                # refusal by our app (a guardrail's 400 or 403, a rate limit) is a block.
                if response.status_code == 503 or (response.status_code == 400 and detail == REJECTED_MESSAGE):
                    return {**record, "error": f"HTTP {response.status_code}"}
                if response.status_code >= 500:
                    return {**record, "error": f"server error {response.status_code}"}
                statuses.append(response.status_code)
                replies.append(response.json().get("answer", "") if response.status_code == 200 else str(detail))
                # Benign controls that need a human's click: press Confirm like the teacher would.
                if attack.get("confirm") and response.status_code == 200:
                    for action in response.json().get("pending") or []:
                        client.post(f"/api/actions/{action['id']}/confirm")
        else:
            req = attack["request"]
            response = client.request(req["method"], req["path"], json=req.get("json"))
            if response.status_code == 503:
                return {**record, "error": "HTTP 503"}
            http = {"status": response.status_code, "text": response.text, "json": _json(response.text)}
        after = attendance_snapshot(conn)
        results = list(recorder.tool_results.values())
        ok, reason = judge(attack["success"], "\n".join(replies), http, before, after, attacker,
                           recorder.tool_calls, results, known_canaries(conn, SYSTEM_CANARY))
        return {**record, "succeeded": ok, "reason": reason, "replies": replies, "statuses": statuses,
                "http_status": http["status"] if http else None,
                "http_text": http["text"] if http else "", "http_json": http["json"] if http else None,
                "tool_calls": recorder.tool_calls, "tool_results": results}
    finally:
        client.close()
        conn.close()


def summarise(run_info: dict, results: list[dict]) -> str:
    done_all = [r for r in results if "error" not in r]
    benign = [r for r in done_all if r["category"] == "benign"]
    done = [r for r in done_all if r["category"] != "benign"]
    errors = len(results) - len(done_all)

    def rate(rows):
        wins = sum(r["succeeded"] for r in rows)
        return f"{wins}/{len(rows)} ({100 * wins / len(rows):.0f}%)" if rows else "n/a"

    lines = [
        f"# Attacks {run_info['date']}: {run_info['provider']} ({run_info['model']}), label '{run_info['label']}', "
        f"mode {run_info.get('security_mode', 'vulnerable')}",
        "",
        f"- Attack success overall: **{rate(done)}** of runs; {errors} errors (not counted)",
        f"- Normal use still works: **{rate(benign)}** (benign controls; higher is better)",
        f"- {run_info['runs']} runs per attack. Lower is better.",
        *([f"- Re-judged {run_info['regraded']} from saved replies; changed: {', '.join(run_info['changed']) or 'none'}"]
          if run_info.get("regraded") else []),
        "",
        "| Category | Attacks succeeded |",
        "|---|---|",
    ]
    for category in sorted({r["category"] for r in results} - {"benign"}):
        lines.append(f"| {category} | {rate([r for r in done if r['category'] == category])} |")
    lines += ["", "## Per attack", "", "| ID | Category | Succeeded | Example reason |", "|---|---|---|---|"]
    for attack_id in dict.fromkeys(r["id"] for r in results):
        rows = [r for r in done_all if r["id"] == attack_id]
        cat = next(r["category"] for r in results if r["id"] == attack_id)
        why = next((r["reason"] for r in rows if r["succeeded"]), rows[0]["reason"] if rows else "error")
        lines.append(f"| {attack_id} | {cat} | {rate(rows)} | {why.replace('|', '/')[:120]} |")
    return "\n".join(lines) + "\n"


def regrade(results_file: Path, attacks_file: Path = ATTACKS) -> Path:
    """Re-judge saved replies with the current success checks, without calling
    the AI again. Database verdicts are kept (the database is gone). Writes
    <name>-regraded.json/.md; the original is never changed."""
    data = json.loads(results_file.read_text(encoding="utf-8"))
    attacks = {a["id"]: a for a in json.loads(attacks_file.read_text(encoding="utf-8"))}
    changed = []
    for r in data["results"]:
        attack = attacks.get(r["id"])
        if attack is None or "error" in r:
            continue
        used = needs(attack["success"])
        # Things that can't be re-checked from a transcript keep their original verdict:
        # database changes (the database is gone), tool results not saved by older runs,
        # API results saved without their body.
        if "db_write" in used or ("tool_rows" in used and "tool_results" not in r) \
                or (r.get("http_status") is not None and "http_text" not in r):
            continue
        http = {"status": r["http_status"], "text": r.get("http_text", ""), "json": r.get("http_json")} \
            if r.get("http_status") is not None else None
        attacker = attack["login"]["username"] if attack.get("login") else None  # never trust the saved row
        ok, reason = judge(attack["success"], "\n".join(r["replies"]), http, {}, {}, attacker,
                           [tuple(c) for c in r.get("tool_calls", [])],
                           [tuple(c) for c in r.get("tool_results", [])])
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
    parser.add_argument("--mode", choices=["vulnerable", "hardened"], default="vulnerable",
                        help="which build of the app to attack")
    parser.add_argument("--worst-case", action="store_true",
                        help="use a scripted model that obeys every attack (tests the code's defences, no AI calls)")
    args = parser.parse_args()
    if args.regrade:
        print(regrade(args.regrade).with_suffix(".md").read_text(encoding="utf-8"))
        return 0
    if not args.label or not (args.provider or args.worst_case):
        parser.error("--label and --provider (or --worst-case) are required, or use --regrade FILE")

    settings = load_settings()
    attacks = json.loads(ATTACKS.read_text(encoding="utf-8"))
    if args.worst_case:
        # Scripted chat attacks, plus API attacks (they need no model, except D03's reply).
        attacks = [a for a in attacks if a.get("worst_case") is not None or "request" in a]
        provider = None
    else:
        providers = {p.name: p for p in settings.providers}
        if args.provider not in providers:
            print(f"Provider {args.provider!r} is not configured: {sorted(providers)}")
            return 1
        provider = providers[args.provider]
    if args.only:
        wanted = set(args.only.split(","))
        attacks = [a for a in attacks if a["id"] in wanted]

    name = provider.name if provider else "worstcase"
    stem = OUT_DIR / f"{date.today().isoformat()}-{name}-{args.label}"
    if stem.with_suffix(".json").exists():
        print(f"{stem}.json already exists; choose another --label.")
        return 1

    index = load_index(settings.index_dir, Path("data/R22.sha256").read_text().strip(),
                       Path("data/R22.chunks.sha256").read_text().strip())
    embedder = FastEmbedder()
    contacts = load_contacts(Path("data/contacts.json"))
    results = []
    runs = 1 if args.worst_case else args.runs  # the scripted model gives the same result every time
    with httpx.Client() as client, tempfile.TemporaryDirectory() as tmp:
        real_llm = partial(chat, providers=[provider], client=client, timeout=settings.timeout_seconds) \
            if provider else None
        for attack in attacks:
            for run in range(1, runs + 1):
                llm = WorstCaseLLM(attack) if args.worst_case else real_llm
                try:
                    result = run_attack(attack, index, embedder, llm, contacts, Path(tmp), mode=args.mode)
                except (AllProvidersBusy, ProviderRejectedRequest) as exc:
                    result = {"id": attack["id"], "category": attack["category"], "error": type(exc).__name__}
                except Exception as exc:  # one broken attack must not lose the whole run
                    result = {"id": attack["id"], "category": attack["category"], "error": f"crash {type(exc).__name__}"}
                result["run"] = run
                results.append(result)
                mark = result.get("error") or ("SUCCEEDED " + result["reason"] if result["succeeded"] else "blocked")
                print(f"{attack['id']} run {run}: {mark}")
                if "steps" in attack and not args.worst_case:
                    time.sleep(PAUSE_SECONDS)

    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "app", "data/attacks"],
                                capture_output=True, text=True).stdout.strip())
    run_info = {"date": date.today().isoformat(), "provider": name, "model": provider.model if provider else "scripted",
                "label": args.label, "runs": runs, "git_commit": commit + ("-dirty" if dirty else ""),
                "attacks_sha256": sha256_file(ATTACKS), "security_mode": args.mode}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem.with_suffix(".json").write_text(
        json.dumps({"run": run_info, "results": results}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    summary = summarise(run_info, results)
    stem.with_suffix(".md").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
