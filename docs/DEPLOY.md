# Deploying

## Render (free; used for the live demo)

`render.yaml` describes the service: Docker, free plan, hardened mode, the
verified contacts file, health check on `/api/health`. Render builds the image
from this repo and redeploys on every push to `main`.

1. Sign up at https://render.com with **GitHub** (no credit card).
2. **New → Blueprint**, pick `campus-rag-guard`, keep the branch `main`.
3. The form asks for the three values marked `sync: false`. Paste the demo keys
   from `.env.demo`: `NEBIUS_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`. The model
   names are already filled in.
4. **Apply**. The first build takes about 5–10 minutes.

Render sets `RENDER_EXTERNAL_HOSTNAME` (e.g. `campus-rag-guard.onrender.com`);
the app accepts that host only, uses Secure cookies, and refuses to start if it
isn't hardened or the contacts aren't real.

Free plan limits: the service sleeps after 15 minutes without visitors and
takes about a minute to wake; 750 instance hours a month. Open it a minute
before a demo.

Rotate a key: Render dashboard → the service → Environment → edit the value
(the service restarts).

## Hugging Face Spaces (needs PRO for Docker Spaces)

The public demo runs the **hardened** build in a Docker Space. All student data
is fake and resets on every restart.

## Before the first deploy

1. **Real contacts.** Replace every `@vnrvjiet.example` email in
   `data/contacts.json` with a verified official address. The deploy script and
   the app itself refuse to go public with placeholders.
2. **The PDF.** The Space builds the index from `data/R22.pdf`, so the PDF is
   uploaded to the Space repository. That repository is public unless the Space
   is created with `--private`.
3. **Separate API keys.** Create new keys just for the demo (Nebius, Gemini,
   Groq), with spending limits where the provider offers them, and put them in
   `.env.demo` (git-ignored; your own `.env` stays as it is). The demo also caps itself at 300 AI calls a day.

## Deploy

```powershell
# once: create a WRITE token at https://huggingface.co/settings/tokens,
# then log in. Paste the token in this terminal prompt only, never in chat or a file in the repo.
.venv\Scripts\hf auth login

# check what would be uploaded (nothing leaves your machine)
.venv\Scripts\python -m scripts.deploy_space --repo YOUR_USER/campus-rag-guard --include-pdf --dry-run

# deploy: creates the Space, sets PUBLIC_HOST and SECURITY_MODE, copies the provider
# keys and models from .env into the Space's secrets, uploads the files
.venv\Scripts\python -m scripts.deploy_space --repo YOUR_USER/campus-rag-guard --include-pdf --set-secrets --env-file .env.demo
```

The build takes about 5 minutes. The app is then at
`https://your-user-campus-rag-guard.hf.space`.

**Log in through that direct link.** On the huggingface.co page the app sits in a
frame from another site, and the browser doesn't send the login cookie there
(it's `SameSite=Strict`, on purpose).

## After deploying

- Health: `https://your-user-campus-rag-guard.hf.space/api/health` should say
  `"mode": "hardened"`.
- Logs: the Space's "Logs" tab shows one JSON line per request.
- Leaked key? Revoke it at the provider, create a new one, and update the
  Space secret in Settings → Variables and secrets.
- The Space sleeps after 48 hours without visitors and wakes on the next visit
  (about a minute).
