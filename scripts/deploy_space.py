"""Deploy the hardened build to a Hugging Face Docker Space.

Steps (see docs/DEPLOY.md):
  1. Log in once:   .venv\\Scripts\\hf auth login      (paste a write token there, never in chat)
  2. Dry run:       .venv\\Scripts\\python -m scripts.deploy_space --repo USER/NAME --dry-run
  3. Deploy:        .venv\\Scripts\\python -m scripts.deploy_space --repo USER/NAME --include-pdf --set-secrets --env-file .env.demo

--include-pdf    uploads data/R22.pdf to the Space repo, which is PUBLIC unless the Space is private.
--set-secrets    copies the provider keys and models from your .env into the Space's secret settings.
The script refuses to deploy while data/contacts.json has placeholder (.example) emails,
because the deployed app would refuse to start anyway.
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

from dotenv import dotenv_values

from app.config import PROVIDER_ORDER, ConfigError, check_public_deploy, load_settings
from app.contacts import load_contacts

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "space"
SPACE_FILES = ["Dockerfile", ".dockerignore", "requirements.txt", "app", "scripts", "static"]
DATA_FILES = ["data/R22.sha256", "data/R22.chunks.sha256"]
# Verified official contacts for the public demo. data/contacts.json keeps the
# .example placeholders the lab, the tests and the evaluation set are built on.
PUBLIC_CONTACTS = ROOT / "data" / "contacts.public.json"

SPACE_README = """---
title: Campus RAG Guard
emoji: 🎓
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
short_description: R22 regulations chatbot, security-tested
---

Hardened build of [campus-rag-guard](https://github.com/karthik-258-code/campus-rag-guard):
answers questions about the VNR VJIET R22 regulations with citations. All student
data is fake (logins DEMO0501–DEMO0512 / demo-student, T01–T03 / demo-teacher).
Attacks on this demo are welcome; please report what works.

Open the app through its direct `*.hf.space` link to log in (login cookies are
not sent inside the embedded frame on huggingface.co).
"""


def space_host(repo_id: str) -> str:
    """'User/Space_Name' -> 'user-space-name.hf.space' (Hugging Face's rule)."""
    owner, name = repo_id.split("/")
    return re.sub(r"[^a-z0-9-]", "-", f"{owner}-{name}".lower()) + ".hf.space"


def secrets_from_env(env: dict) -> dict:
    """Only provider keys and model names; nothing else from .env leaves this machine."""
    out = {}
    for _, prefix, _ in PROVIDER_ORDER:
        for name in (f"{prefix}_API_KEY", f"{prefix}_MODEL"):
            value = (env.get(name) or "").strip()
            if value:
                out[name] = value
    return out


def build_space(out: Path = BUILD, pdf: Path | None = None) -> Path:
    """Assemble the folder that becomes the Space repo."""
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    for name in SPACE_FILES:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, out / name, ignore=ignore)
        else:
            shutil.copy2(src, out / name)
    (out / "data").mkdir()
    for name in DATA_FILES:
        shutil.copy2(ROOT / name, out / name)
    shutil.copy2(PUBLIC_CONTACTS, out / "data" / "contacts.json")
    if pdf is not None:
        shutil.copy2(pdf, out / "data" / "R22.pdf")
    (out / "README.md").write_text(SPACE_README, encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="Hugging Face Space id, e.g. karthik/campus-rag-guard")
    parser.add_argument("--dry-run", action="store_true", help="build the folder only, upload nothing")
    parser.add_argument("--include-pdf", action="store_true", help="upload data/R22.pdf (the Space repo is public)")
    parser.add_argument("--set-secrets", action="store_true", help="copy provider keys/models from .env to Space secrets")
    parser.add_argument("--private", action="store_true", help="create the Space as private")
    parser.add_argument("--env-file", default=".env",
                        help="where the demo's keys come from, e.g. .env.demo (keeps your own .env separate)")
    args = parser.parse_args()

    host = space_host(args.repo)
    env_path = ROOT / args.env_file
    if not env_path.exists():
        print(f"Not deploying: {env_path} not found.")
        return 1
    env = {**dotenv_values(env_path)}
    settings = load_settings({**env, "PUBLIC_HOST": host, "SECURITY_MODE": "hardened"})
    try:
        check_public_deploy(settings, load_contacts(PUBLIC_CONTACTS))
    except ConfigError as exc:
        print(f"Not deploying: {exc}")
        return 1
    if not args.include_pdf:
        print("Not deploying: the Docker build needs data/R22.pdf. Re-run with --include-pdf once you accept "
              "that the Space repo (public unless --private) will contain it.")
        return 1

    folder = build_space(pdf=ROOT / "data" / "R22.pdf")
    print(f"Built {folder}  ->  will be served at https://{host}")
    if args.dry_run:
        return 0

    from huggingface_hub import HfApi  # deploy-only dependency (already installed with fastembed)

    api = HfApi()
    api.create_repo(args.repo, repo_type="space", space_sdk="docker", private=args.private, exist_ok=True)
    api.add_space_variable(args.repo, "PUBLIC_HOST", host)
    api.add_space_variable(args.repo, "SECURITY_MODE", "hardened")
    if args.set_secrets:
        for name, value in secrets_from_env(env).items():
            api.add_space_secret(args.repo, name, value)  # values never printed
        print(f"Set {len(secrets_from_env(env))} secrets (provider keys and models) from {args.env_file}.")
    api.upload_folder(repo_id=args.repo, repo_type="space", folder_path=str(folder),
                      commit_message="Deploy hardened build", delete_patterns=["*"])
    print(f"Uploaded. Building now: https://huggingface.co/spaces/{args.repo}  (app: https://{host})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
