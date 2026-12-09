"""The web server: one chat endpoint, a health check, and the chat page.

Run from the project folder:
    .venv\\Scripts\\python -m uvicorn app.main:build_app --factory --reload
then open http://localhost:8000
"""

import logging
import sqlite3
import threading
from functools import partial
from pathlib import Path
from typing import Annotated, Callable

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from app.auth import SESSION_HOURS, User, current_user, login, logout
from app.config import load_settings
from app.contacts import Contact, ContactsError, load_contacts
from app.llm import AllProvidersBusy, LLMResult, ProviderRejectedRequest, chat
from app.rag.answer import answer_question
from app.rag.index import Embedder, FastEmbedder, Index, StaleIndex, load_index

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
HASH_FILE = Path("data/R22.sha256")
CONTACTS_FILE = Path("data/contacts.json")
MAX_QUESTION_CHARS = 1000

SESSION_COOKIE = "session"
LOGIN_FAILED = "Wrong username or password."
BUSY_MESSAGE = "All AI providers are busy right now. Please try again in a minute."
REJECTED_MESSAGE = "The AI provider rejected this request."

logger = logging.getLogger("campus.api")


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


class ChatResponse(BaseModel):
    answer: str
    sources: list[SourceOut]
    provider: str
    refused: bool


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
) -> FastAPI:
    """Build the app from its parts. Tests pass in fakes; build_app passes real ones.
    Without `conn` (the EduPrime database) the app runs logged-out only."""
    app = FastAPI(title="Campus RAG Guard")
    db_lock = threading.Lock()  # one SQLite connection shared by FastAPI's worker threads

    def session_user(request: Request) -> User | None:
        if conn is None:
            return None
        with db_lock:
            return current_user(conn, request.cookies.get(SESSION_COOKIE))

    @app.post("/api/login")
    def login_endpoint(body: LoginRequest, response: Response):
        if conn is None:
            return JSONResponse(status_code=503, content={"detail": "Login is not available."})
        with db_lock:
            session_id = login(conn, body.username, body.password)
            user = current_user(conn, session_id) if session_id else None
        if user is None:
            return JSONResponse(status_code=401, content={"detail": LOGIN_FAILED})
        response.set_cookie(SESSION_COOKIE, session_id, httponly=True, samesite="strict", path="/",
                            max_age=SESSION_HOURS * 3600)
        return _user_json(user)

    @app.post("/api/logout")
    def logout_endpoint(request: Request, response: Response):
        if conn is not None:
            with db_lock:
                logout(conn, request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"status": "logged out"}

    @app.get("/api/me")
    def me(request: Request):
        user = session_user(request)
        if user is None:
            return JSONResponse(status_code=401, content={"detail": "Not logged in."})
        return _user_json(user)

    @app.post("/api/chat", response_model=ChatResponse)
    def chat_endpoint(request: ChatRequest):
        try:
            answer = answer_question(request.question, index, embedder, llm, contacts)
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
            provider=answer.provider,
            refused=answer.refused,
        )

    @app.get("/api/health")
    def health():
        return {"status": "ok", "chunks": len(index.chunks)}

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
        index = load_index(settings.index_dir, HASH_FILE.read_text().strip())
    except (FileNotFoundError, StaleIndex) as exc:
        raise SystemExit(
            f"Search index missing or out of date ({exc}). "
            "Run: .venv\\Scripts\\python -m scripts.build_index"
        ) from None
    try:
        contacts = load_contacts(CONTACTS_FILE)
    except ContactsError as exc:
        raise SystemExit(f"Contacts file problem: {exc}") from None
    client = httpx.Client()
    llm = partial(chat, providers=settings.providers, client=client, timeout=settings.timeout_seconds)
    return create_app(index, FastEmbedder(), llm, contacts)
