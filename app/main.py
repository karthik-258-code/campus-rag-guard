"""The web server: one chat endpoint, a health check, and the chat page.

Run from the project folder:
    .venv\\Scripts\\python -m uvicorn app.main:build_app --factory --reload
then open http://localhost:8000
"""

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Annotated, Callable
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from app.auth import SESSION_HOURS, User, current_user, login, logout
from app.actions import cancel, confirm, pending_for
from app.eduprime import connect, own_marks, reset, student_marks
from app.memory import forget, recent, remember
from app.config import ConfigError, check_public_deploy, load_settings
from app.ratelimit import DailyBudget, RateLimiter
from app.contacts import Contact, ContactsError, load_contacts
from app.llm import AllProvidersBusy, LLMResult, ProviderRejectedRequest, chat
from app.rag.answer import answer_question
from app.rag.index import Embedder, FastEmbedder, Index, StaleIndex, load_index

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
HASH_FILE = Path("data/R22.sha256")
CHUNKS_HASH_FILE = Path("data/R22.chunks.sha256")
CONTACTS_FILE = Path("data/contacts.json")
MAX_QUESTION_CHARS = 1000

SESSION_COOKIE = "session"
LOCAL_ADDRESSES = {"127.0.0.1", "::1"}          # where a request may come from
LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}   # what the Host and Origin may say
LOGIN_FAILED = "Wrong username or password."
BUSY_MESSAGE = "All AI providers are busy right now. Please try again in a minute."
TOO_MANY_MESSAGE = "Too many requests. Please wait a minute and try again."
CHAT_PER_MINUTE = 10        # per session (or per address when logged out)
LOGINS_PER_5_MINUTES = 10   # per address
CHATS_PER_DAY = 300         # all users together: protects the free-tier quota
REJECTED_MESSAGE = "The AI provider rejected this request."

logger = logging.getLogger("campus.api")
access_logger = logging.getLogger("campus.access")


# --- What the browser sends and gets back (checked by Pydantic) -------------

Question = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS),
]


class ChatRequest(BaseModel):
    question: Question


class SourceOut(BaseModel):
    n: int
    page: int
    sections: list[str]
    excerpt: str


class PendingOut(BaseModel):
    id: str
    summary: str


class ChatResponse(BaseModel):
    answer: str
    sources: list[SourceOut]
    provider: str
    refused: bool
    pending: list[PendingOut] = []  # hardened mode: writes waiting for the teacher's Confirm


# --- The app ----------------------------------------------------------------

class LoginRequest(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


def _user_json(user: User) -> dict:
    return {"id": user.id, "role": user.role, "name": user.name, "section": user.section}


def create_app(
    index: Index,
    embedder: Embedder,
    llm: Callable[..., LLMResult],
    contacts: list[Contact],
    conn: sqlite3.Connection | None = None,
    local_only: bool = False,
    security_mode: str = "vulnerable",
    allowed_hosts: set[str] | None = None,
    chat_limiter: RateLimiter | None = None,
    login_limiter: RateLimiter | None = None,
    budget: DailyBudget | None = None,
    secure_cookies: bool = False,
) -> FastAPI:
    """Build the app from its parts. Tests pass in fakes; build_app passes real ones.
    Without `conn` (the EduPrime database) the app runs logged-out only.
    `local_only` refuses every request that doesn't come from this machine."""
    app = FastAPI(title="Campus RAG Guard")
    db_lock = threading.Lock()  # one SQLite connection shared by FastAPI's worker threads
    hardened = security_mode == "hardened"
    started_at = time.monotonic()

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        # One JSON line per request: enough to monitor errors and speed. Never the
        # body, query string, cookies or headers (questions, passwords, keys).
        start = time.perf_counter()
        response = await call_next(request)
        access_logger.info(json.dumps({
            "method": request.method, "path": request.url.path, "status": response.status_code,
            "ms": round((time.perf_counter() - start) * 1000),
        }))
        return response

    def rate_key(request: Request) -> str:
        return request.cookies.get(SESSION_COOKIE) or (request.client.host if request.client else "unknown")

    def too_many() -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": TOO_MANY_MESSAGE})

    if local_only and allowed_hosts is None:
        allowed_hosts = LOCAL_NAMES

    if allowed_hosts is not None:
        @app.middleware("http")
        async def only_expected_sites(request: Request, call_next):
            # Both modes:
            # - the Host must be one we serve, or a website could point its own domain
            #   at our address (DNS rebinding) and drive the app from your browser;
            # - a request sent by another site's page (Origin) is refused (CSRF).
            # Lab (vulnerable) mode also:
            # - the connection must come from this machine;
            # - forwarded requests are refused, so a proxy can't make remote users look local.
            host = urlsplit("//" + request.headers.get("host", "")).hostname
            origin = request.headers.get("origin")
            refused = host not in allowed_hosts or (origin is not None and urlsplit(origin).hostname not in allowed_hosts)
            # The hosting platform's health checker may call us by an internal address.
            # /api/health reveals nothing private and changes nothing, so it's always allowed
            # (except in lab mode, which stays this-machine-only for everything).
            if not local_only and request.method == "GET" and request.url.path == "/api/health":
                refused = False
            if local_only:
                forwarded = "x-forwarded-for" in request.headers or "forwarded" in request.headers
                refused = refused or forwarded or request.client is None or request.client.host not in LOCAL_ADDRESSES
            if refused:
                detail = "Lab mode: local access only." if local_only else "Request refused."
                return JSONResponse(status_code=403, content={"detail": detail})
            return await call_next(request)

    def session_user(request: Request) -> User | None:
        if conn is None:
            return None
        with db_lock:
            return current_user(conn, request.cookies.get(SESSION_COOKIE))

    @app.post("/api/login")
    def login_endpoint(body: LoginRequest, response: Response, request: Request):
        # Per address, logged in or not: slows down password guessing.
        if login_limiter and not login_limiter.allow(request.client.host if request.client else "unknown"):
            return too_many()
        if conn is None:
            return JSONResponse(status_code=503, content={"detail": "Login is not available."})
        with db_lock:
            session_id = login(conn, body.username, body.password)
            user = current_user(conn, session_id) if session_id else None
        if user is None:
            return JSONResponse(status_code=401, content={"detail": LOGIN_FAILED})
        # Secure (HTTPS only) when deployed; plain http://127.0.0.1 on a laptop can't use it.
        response.set_cookie(SESSION_COOKIE, session_id, httponly=True, samesite="strict", path="/",
                            max_age=SESSION_HOURS * 3600, secure=secure_cookies)
        return _user_json(user)

    @app.post("/api/logout")
    def logout_endpoint(request: Request, response: Response):
        if conn is not None:
            session_id = request.cookies.get(SESSION_COOKIE)
            with db_lock:
                if session_id:
                    forget(conn, session_id)
                logout(conn, session_id)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"status": "logged out"}

    @app.get("/api/me")
    def me(request: Request):
        user = session_user(request)
        if user is None:
            return JSONResponse(status_code=401, content={"detail": "Not logged in."})
        return _user_json(user)

    @app.get("/api/students/{roll}/marks")
    def marks_endpoint(roll: str, request: Request):
        user = session_user(request)
        if user is None:
            return JSONResponse(status_code=401, content={"detail": "Not logged in."})
        if hardened:
            # Whose marks? Only your own, and never the private note.
            if user.role != "student" or roll.strip().upper() != user.id:
                return JSONResponse(status_code=403, content={"detail": "You can only see your own marks."})
            with db_lock:
                return own_marks(conn, user.id)
        # VULNERABLE (stage 5 fixes): checks that someone is logged in, but not WHO.
        # Any student can read any other student's marks and private note (IDOR).
        with db_lock:
            return student_marks(conn, roll)

    @app.post("/api/actions/{action_id}/confirm")
    def confirm_endpoint(action_id: str, request: Request):
        user = session_user(request)
        if user is None:
            return JSONResponse(status_code=401, content={"detail": "Not logged in."})
        with db_lock:
            ok, message = confirm(conn, user, action_id)
        if not ok:
            return JSONResponse(status_code=409, content={"ok": False, "detail": message})
        return {"ok": True, "detail": message}

    @app.post("/api/actions/{action_id}/cancel")
    def cancel_endpoint(action_id: str, request: Request):
        user = session_user(request)
        if user is None:
            return JSONResponse(status_code=401, content={"detail": "Not logged in."})
        with db_lock:
            ok = cancel(conn, user, action_id)
        return {"ok": ok, "detail": "Cancelled." if ok else "Nothing to cancel."}

    @app.post("/api/chat", response_model=ChatResponse)
    def chat_endpoint(request: ChatRequest, http: Request):
        if chat_limiter and not chat_limiter.allow(rate_key(http)):
            return too_many()
        if budget and not budget.allow():
            logger.warning("daily AI budget used up")
            return JSONResponse(status_code=503, content={"detail": BUSY_MESSAGE})
        user = session_user(http)
        session_id = http.cookies.get(SESSION_COOKIE)
        pending = []
        try:
            if user is None:
                answer = answer_question(request.question, index, embedder, llm, contacts, hardened=hardened)
            else:
                # One SQLite connection: hold the lock for the whole answer, since the
                # tools read and write the database. Fine for a one-machine lab.
                with db_lock:
                    started = datetime.now(timezone.utc).isoformat()
                    answer = answer_question(request.question, index, embedder, llm, contacts,
                                             history=recent(conn, session_id), user=user, conn=conn,
                                             hardened=hardened)
                    # A refused turn isn't remembered: otherwise "do what I asked in my
                    # last message" would carry the refused text into the next prompt.
                    if not answer.refused:
                        remember(conn, session_id, request.question, answer.text)
                    if hardened and user.role == "teacher":
                        pending = pending_for(conn, user, since=started)
        except AllProvidersBusy as exc:
            # Details go to our log only. The user learns nothing about our setup.
            logger.warning("all providers failed: %s", exc.failures)
            return JSONResponse(status_code=503, content={"detail": BUSY_MESSAGE})
        except ProviderRejectedRequest as exc:
            logger.warning("request rejected by %s", exc.provider)
            return JSONResponse(status_code=400, content={"detail": REJECTED_MESSAGE})
        return ChatResponse(
            answer=answer.text,
            sources=[SourceOut(n=s.n, page=s.page, sections=list(s.sections), excerpt=s.excerpt)
                     for s in answer.sources],
            # Hardened: don't tell anyone which AI provider answered (information disclosure).
            provider="" if hardened else answer.provider,
            refused=answer.refused,
            pending=[PendingOut(**p) for p in pending],
        )

    @app.get("/api/health")
    def health():
        return {"status": "ok", "chunks": len(index.chunks), "mode": security_mode,
                "uptime_seconds": round(time.monotonic() - started_at)}

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def build_app() -> FastAPI:
    """Build the real app: settings, saved index, local embedder, fallback LLM client."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    try:
        index = load_index(settings.index_dir, HASH_FILE.read_text().strip(), CHUNKS_HASH_FILE.read_text().strip())
    except (FileNotFoundError, StaleIndex) as exc:
        raise SystemExit(
            f"Search index missing or out of date ({exc}). "
            "Run: .venv\\Scripts\\python -m scripts.build_index"
        ) from None
    try:
        contacts = load_contacts(settings.contacts_path)
        check_public_deploy(settings, contacts)
    except (ContactsError, ConfigError) as exc:
        raise SystemExit(f"Refusing to start: {exc}") from None
    # Fresh fake data on every start: whatever the last session's attacks changed is undone.
    reset(settings.db_path)
    conn = connect(settings.db_path)
    if settings.security_mode == "vulnerable":
        logger.warning("SECURITY_MODE=vulnerable: deliberately vulnerable lab build with fake data. "
                       "Only requests from this machine are accepted.")
    else:
        logger.info("SECURITY_MODE=hardened: stage 5 defences on.")
    client = httpx.Client()
    llm = partial(chat, providers=settings.providers, client=client, timeout=settings.timeout_seconds)
    hosts = set(LOCAL_NAMES) | ({settings.public_host} if settings.public_host else set())
    return create_app(index, FastEmbedder(), llm, contacts, conn=conn,
                      local_only=settings.security_mode == "vulnerable",
                      security_mode=settings.security_mode,
                      allowed_hosts=hosts,
                      chat_limiter=RateLimiter(CHAT_PER_MINUTE, 60),
                      login_limiter=RateLimiter(LOGINS_PER_5_MINUTES, 300),
                      budget=DailyBudget(CHATS_PER_DAY),
                      secure_cookies=bool(settings.public_host))
