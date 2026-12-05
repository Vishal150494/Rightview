import hmac
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import access, accounts, answers, index, search
from .embeddings import EmbeddingError
from .instance import instance_lock
from .lock import shared_lock
from .models import MODEL_FAILURE, ModelError, OllamaModel
from .reconcile import reconcile
from .settings import load_settings, session_secret


@dataclass
class Identity:
    username: str
    roles: list[str]
    csrf_token: str


@dataclass
class SearchQuestion:
    __pydantic_config__ = {"extra": "forbid"}
    question: Annotated[str, Body(min_length=1, max_length=500)]


@dataclass
class SearchHit:
    file_id: int
    folder: str
    name: str
    page: int
    chunk_no: int
    text: str
    score: float


@dataclass
class SearchResults:
    personal: bool
    results: list[SearchHit]


@dataclass
class Source:
    file_id: int
    folder: str
    name: str
    page: int


@dataclass
class Answer:
    answer: str
    refused: bool
    sources: list[Source]


def current_user(request: Request) -> Identity:
    session = accounts.get_session(request.cookies.get("rv_session"))
    if session is None:
        raise HTTPException(401, "Login required")
    user = accounts.get_user(session["username"])
    if user is None:
        raise HTTPException(401, "Login required")
    return Identity(session["username"], user["roles"], session["csrf_token"])


def protect_changes(request: Request):
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    if request.scope["endpoint"] is login:
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415, "JSON required")
        origins = request.headers.getlist("origin")
        if origins and origins != [f"{request.url.scheme}://{request.headers['host']}"]:
            raise HTTPException(403, "Invalid origin")
        return
    user = current_user(request)
    supplied = request.headers.get("x-csrf-token", "")
    if not supplied.isascii() or not hmac.compare_digest(supplied, user.csrf_token):
        raise HTTPException(403, "Invalid CSRF token")


def _failure_count(failures, username, now):
    count, last = failures.get(username, (0, 0))
    if count >= 5 and now - last < 60:
        raise HTTPException(429, "Try again later")
    return count if count < 5 and now - last < 900 else 0


def login(request: Request, response: Response, username: str = Body(), password: str = Body()) -> Identity:
    state = request.app.state
    with state.login_lock:
        now = monotonic()
        state.failures = {name: entry for name, entry in state.failures.items() if now - entry[1] < 900}
        _failure_count(state.failures, username, now)
    valid = accounts.check_password(username, password)
    with state.login_lock:
        now = monotonic()
        count = _failure_count(state.failures, username, now)
        if not valid:
            state.failures[username] = (count + 1, now)
            raise HTTPException(401, "Invalid username or password")
        state.failures.pop(username, None)
    cookie, csrf = accounts.create_session(username)
    response.set_cookie("rv_session", cookie, httponly=True, samesite="strict", path="/")
    return Identity(username, accounts.get_user(username)["roles"], csrf)


def create_app(embedder, rules_path, model=None):
    if model is None:
        model = OllamaModel()

    @asynccontextmanager
    async def lifespan(app):
        with ExitStack() as lifetime:
            with shared_lock:
                settings = load_settings()
                lifetime.enter_context(instance_lock(settings.data_dir))
                session_secret()
                users = accounts.all_users()
                if not users:
                    raise access.SettingsError("No user accounts. For the demo, run python -m scripts.setup_demo first.")
                access.load_rules(rules_path, users)
                index.check_dimension(embedder.dimension)
                app.state.reconcile_report = reconcile(embedder)
                accounts.delete_expired_sessions()
                app.state.failures = {}
                app.state.login_lock = Lock()
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None,
                  telemetry={"auto_configure": False}, dependencies=[Depends(protect_changes)])

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        # FastAPI's default validation details can echo submitted credentials.
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    app.post("/api/login")(login)

    @app.get("/api/me")
    def me(user: Identity = Depends(current_user)) -> Identity:
        return user

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        accounts.delete_session(request.cookies["rv_session"])
        response.delete_cookie("rv_session", path="/", httponly=True, samesite="strict")
        return {"status": "ok"}

    @app.post("/api/search")
    def find(body: SearchQuestion, user: Identity = Depends(current_user)) -> SearchResults:
        personal = search.is_personal(body.question)
        try:
            # Resolve names from current accounts inside the retrieval lock.
            hits = search.search(user.username, body.question, embedder, personal=personal, named=None)
        except EmbeddingError:
            raise HTTPException(503, "Search is unavailable") from None
        return SearchResults(personal, [SearchHit(**hit) for hit in hits])

    @app.post("/api/ask")
    def ask(body: SearchQuestion, user: Identity = Depends(current_user)) -> Answer:
        try:
            return answers.answer(user.username, body.question, embedder, model,
                                  search.is_personal(body.question))
        except EmbeddingError:
            raise HTTPException(503, "Search is unavailable") from None
        except ModelError:
            raise HTTPException(503, MODEL_FAILURE) from None

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return app
