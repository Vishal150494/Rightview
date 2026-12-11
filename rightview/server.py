import hmac
import logging
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated
from urllib.parse import unquote

from anyio import to_thread
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import access, accounts, answer_stream, answers, index, pipeline, search, store
from .embeddings import EmbeddingError
from .instance import instance_lock
from .lock import shared_lock
from .models import MODEL_FAILURE, ModelError, OllamaModel
from .reconcile import reconcile
from .settings import load_settings, session_secret


logger = logging.getLogger(__name__)
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def add_headers(message: Message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in (
                    ("X-Content-Type-Options", "nosniff"),
                    ("Referrer-Policy", "no-referrer"),
                    ("X-Frame-Options", "DENY"),
                ):
                    if name not in headers:
                        headers[name] = value
                if (headers.get("content-type", "").split(";", 1)[0].strip().lower() == "text/html"
                        and "Content-Security-Policy" not in headers):
                    headers["Content-Security-Policy"] = CSP
            await send(message)

        await self.app(scope, receive, add_headers)


def _safe_path(request: Request):
    raw = request.scope.get("raw_path", request.url.path.encode("utf-8"))
    path = raw.decode("latin-1")
    while "%" in path:
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    if (not path.startswith("/") or "//" in path or "\\" in path or "\x00" in path
            or any(segment.startswith(".") or ":" in segment for segment in path.split("/") if segment)):
        return None
    return path


def _static_file(static_dir: Path, relative: str):
    file = (static_dir / relative).resolve()
    return file if file.is_relative_to(static_dir) and file.is_file() else None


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


@dataclass
class AccessUser:
    username: str
    roles: list[str]
    employee_folder: str | None


@dataclass
class AccessFolder:
    folder: str
    read_from: str | None
    read_grants: list[str]
    readers: list[str]
    add_from: str | None
    add_grants: list[str]
    adders: list[str]


@dataclass
class AccessFile:
    file_id: int
    folder: str
    name: str
    status: str
    override: list[str] | None
    readers: list[str]


@dataclass
class AccessMap:
    users: list[AccessUser]
    folders: list[AccessFolder]
    files: list[AccessFile]


@dataclass
class OverrideBody:
    __pydantic_config__ = {"extra": "forbid"}
    grants: list[str]


def _access_file(row, usernames):
    path = f"{row['folder']}/{row['name']}"
    return AccessFile(row["file_id"], row["folder"], row["name"], row["status"],
                      row["override"],
                      [name for name in usernames if access.may_read(name, path, row["override"])])


def _admin_store_error(error):
    if isinstance(error, store.FileMissing):
        return HTTPException(404, "File not found")
    if isinstance(error, store.OverrideMissing):
        return HTTPException(404, "No override")
    return HTTPException(503, "Catalog unavailable")


def _current_access_file(file_id):
    row = next((row for row in store.access_files() if row["file_id"] == file_id), None)
    if row is None:
        raise store.FileMissing("File operation refused")
    usernames = [user["username"] for user in access.users_snapshot()]
    return _access_file(row, usernames)


def current_user(request: Request) -> Identity:
    session = accounts.get_session(request.cookies.get("rv_session"))
    if session is None:
        raise HTTPException(401, "Login required")
    user = accounts.get_user(session["username"])
    if user is None:
        raise HTTPException(401, "Login required")
    return Identity(session["username"], user["roles"], session["csrf_token"])


def require_admin(user: Identity = Depends(current_user)) -> Identity:
    if "Admin" not in user.roles:
        raise HTTPException(403, "Admin role required")
    return user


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


def create_app(embedder, rules_path, model=None, *, static_dir=None):
    if model is None:
        model = OllamaModel()
    static_dir = Path(static_dir if static_dir is not None else
                      Path(__file__).resolve().parents[1] / "frontend" / "dist").resolve()

    @contextmanager
    def startup(settings):
        if settings.data_dir.resolve().is_relative_to(static_dir):
            raise access.SettingsError("Data folder cannot be inside public frontend files")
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
                if _static_file(static_dir, "index.html") is None:
                    logger.info("Frontend not built")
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
    app.add_middleware(SecurityHeadersMiddleware)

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

    @app.get("/api/admin/access-map")
    def access_map(user: Identity = Depends(require_admin)) -> AccessMap:
        with shared_lock:
            try:
                users = access.users_snapshot()
                names = [item["username"] for item in users]
                files = store.access_files()
                folders = set()
                for path in access.rule_folders() + [row["folder"] for row in files]:
                    parts = path.split("/")
                    folders.update("/".join(parts[:n]) for n in range(1, len(parts) + 1))
                entries = []
                for folder in sorted(folders):
                    read_from, read_grants, readers = access.rule_for(folder, "read")
                    add_from, add_grants, adders = access.rule_for(folder, "add")
                    entries.append(AccessFolder(folder, read_from, read_grants, readers,
                                                add_from, add_grants, adders))
                return AccessMap([AccessUser(**item) for item in users], entries,
                                 [_access_file(row, names) for row in files])
            except store.StoreError:
                raise HTTPException(503, "Catalog unavailable") from None

    @app.put("/api/admin/files/{file_id}/override")
    def set_file_override(file_id: int, body: OverrideBody,
                          user: Identity = Depends(require_admin)) -> AccessFile:
        with shared_lock:
            try:
                store.set_override(user.username, file_id, body.grants)
                return _current_access_file(file_id)
            except access.OverrideGrantError as error:
                raise HTTPException(422, str(error)) from None
            except store.StoreError as error:
                raise _admin_store_error(error) from None

    @app.delete("/api/admin/files/{file_id}/override")
    def clear_file_override(file_id: int, user: Identity = Depends(require_admin)) -> AccessFile:
        with shared_lock:
            try:
                store.remove_override(user.username, file_id)
                return _current_access_file(file_id)
            except store.StoreError as error:
                raise _admin_store_error(error) from None

    @app.delete("/api/admin/files/{file_id}")
    def remove_file(file_id: int, user: Identity = Depends(require_admin)) -> dict[str, str]:
        with shared_lock:
            try:
                pipeline.remove(user.username, file_id)
            except store.StoreError as error:
                raise _admin_store_error(error) from None
            return {"status": "ok"}

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    async def unknown_api(request: Request):
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    app.router.add_route("/api/{path:path}", unknown_api,
                         methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"])

    @app.api_route("/assets/{file_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def asset(request: Request, file_path: str):
        requested = _safe_path(request)
        if (not file_path or requested is None or not requested.startswith("/assets/")
                or _static_file(static_dir, "index.html") is None):
            raise HTTPException(404)
        file = _static_file(static_dir, requested[1:])
        if file is None:
            raise HTTPException(404)
        return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def frontend(request: Request, path: str):
        requested = _safe_path(request)
        if requested is None or path == "api" or path.startswith("api/"):
            raise HTTPException(404)
        index_file = _static_file(static_dir, "index.html")
        if index_file is None:
            raise HTTPException(404, "Frontend not built")
        relative = requested[1:]
        if relative and "/" not in relative:
            file = _static_file(static_dir, relative)
            if file is not None:
                return FileResponse(file, headers={"Cache-Control": "no-cache"})
        return FileResponse(index_file, media_type="text/html",
                            headers={"Cache-Control": "no-store"})

    return app
