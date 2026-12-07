import hmac
import logging
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Annotated

from anyio import to_thread
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import access, accounts, answer_stream, answers, index, search, store
from .embeddings import EmbeddingError
from .instance import instance_lock
from .lock import shared_lock
from .models import MODEL_FAILURE, ModelError, OllamaModel
from .reconcile import reconcile
from .settings import load_settings, session_secret


logger = logging.getLogger(__name__)


class SafeErrorsMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def track_start(message: Message):
            nonlocal started
            await send(message)
            if message["type"] == "http.response.start":
                started = True

        try:
            await self.app(scope, receive, track_start)
        except Exception as error:
            route = scope.get("route")
            logger.error("%s %s", type(error).__name__, getattr(route, "path", "unknown"))
            try:
                if started:
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                else:
                    response = JSONResponse({"detail": "Internal error"}, status_code=500)
                    await response(scope, receive, send)
            except Exception:
                # The client or server may have already closed the response.
                pass


def _file_status():
    counts = dict(ready=0, pending=0, unreadable=0, missing=0, changed=0)
    problems = []
    for row in store.file_statuses():
        counts[row["status"]] += 1
        if row["status"] != "ready":
            problems.append(FileProblem(**row))
    return counts, problems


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


@dataclass
class FileProblem:
    file_id: int
    folder: str
    name: str
    status: str


@dataclass
class AdminStatus:
    startup: dict[str, int]
    files: dict[str, int]
    problems: list[FileProblem]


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

    @contextmanager
    def startup(settings):
        with instance_lock(settings.data_dir):
            with shared_lock:
                session_secret()
                users = accounts.all_users()
                if not users:
                    raise access.SettingsError("No user accounts. For the demo, run python -m scripts.setup_demo first.")
                access.load_rules(rules_path, users)
                store.ensure_catalog()
                index.check_dimension(embedder.dimension)
                app.state.reconcile_report = reconcile(embedder)
                store.mark_unfinished_questions_stopped()
                accounts.delete_expired_sessions()
                app.state.failures = {}
                app.state.login_lock = Lock()
                counts, problems = _file_status()
                logger.info("Rightview ready: %d ready, %d problems", counts["ready"], len(problems))
            yield

    @asynccontextmanager
    async def lifespan(app):
        with startup(load_settings()):
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None,
                  telemetry={"auto_configure": False}, dependencies=[Depends(protect_changes)])
    app.state.startup = startup

    # Starlette re-raises errors handled by its outer 500 handler to the server.
    # Catch them here so uvicorn never logs the original exception.
    app.add_middleware(SafeErrorsMiddleware)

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
            hits = search.audited_search(user.username, body.question, embedder,
                                         personal, answers.RELEVANCE_FLOOR)
        except EmbeddingError:
            raise HTTPException(503, "Search is unavailable") from None
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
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
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None

    @app.post("/api/ask/stream", response_class=StreamingResponse,
              responses={200: {"content": {"text/event-stream": {}}}})
    async def ask_stream(body: SearchQuestion, user: Identity = Depends(current_user)):
        question = body.question
        personal = search.is_personal(question)
        try:
            row_id = await to_thread.run_sync(store.begin_question, user.username, question, personal)
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        return answer_stream.response(row_id, user.username, question, personal, embedder, model)

    @app.get("/api/admin/status")
    def status(user: Identity = Depends(current_user)) -> AdminStatus:
        if "Admin" not in user.roles:
            raise HTTPException(403, "Admin role required")
        with shared_lock:
            files, problems = _file_status()
            return AdminStatus(app.state.reconcile_report["counts"], files, problems)

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return app
