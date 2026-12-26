import csv
import hmac
import io
import json
import logging
import re
import unicodedata
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from itertools import count
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import unquote

from anyio import get_cancelled_exc_class, to_thread
from fastapi import Body, Depends, FastAPI, HTTPException, Path as PathParameter, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import StrictBool, StringConstraints
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import access, accounts, answer_stream, answers, index, leak_check, pipeline, search, store
from .answer_queue import BUSY, STOPPED, AnswerQueue, QueueBusy, QueueStopped
from .embeddings import EmbeddingError
from .instance import instance_lock
from .lock import shared_lock
from .models import MODEL_FAILURE, ModelError, OllamaModel
from .reconcile import reconcile
from .settings import load_settings, session_secret
from .upload_form import multipart_schema, read_pdf, upload_form, validate_folder, validate_name, validate_top_name


logger = logging.getLogger(__name__)
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")
_history_order = count(1)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope["method"] == "POST" and scope["path"] == "/api/ask/stream":
            # Record arrival before authentication or the shared lock can delay acceptance.
            scope["rightview.ask_order"] = next(_history_order)

        async def add_headers(message: Message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                path = scope["path"].rstrip("/")
                if path.startswith("/api/history/") or path in (
                    "/api/history", "/api/admin/audit", "/api/admin/audit/clear", "/api/admin/audit/export",
                    "/api/admin/leak-check", "/api/admin/leak-check/cancel",
                ):
                    headers["Cache-Control"] = "no-store"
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


ADMIN_QUESTION_REFUSAL = "Admin accounts cannot ask questions. Use your own employee account."


def can_ask(user: Identity):
    if "Admin" in user.roles:
        raise HTTPException(403, ADMIN_QUESTION_REFUSAL)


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
class HistoryEntry:
    id: int
    asked_at: str
    question: str
    status: Literal["running", "stopped", "failed", "answered", "hidden"]
    answer: str | None
    refused: bool
    sources: list[Source]


@dataclass
class HistoryPage:
    username: str
    entries: list[HistoryEntry]
    has_more: bool


def _history_entry(row, username, ready):
    entry = HistoryEntry(row["id"], row["asked_at"], row["question"], row["status"], None, False, [])
    if entry.status not in ("answered", "refused"):
        return entry
    entry.status = "hidden"
    if ready is None:
        return entry
    if row["status"] == "refused":
        return HistoryEntry(entry.id, entry.asked_at, entry.question, "answered", answers.REFUSAL, True, [])
    try:
        sent = json.loads(row["sent_files"])
        citations = json.loads(row["sources"])
        if not (isinstance(sent, list) and sent and isinstance(citations, list) and citations
                and isinstance(row["answer"], str)):
            return entry
        files = {}
        for item in sent:
            file_id = item["file_id"]
            file = ready[file_id]
            path = f"{file['folder']}/{file['name']}"
            override = file["override"]
            if (override is not None and (not isinstance(override, list)
                                          or not all(isinstance(grant, str) for grant in override))):
                return entry
            if file["fingerprint"] != item["fingerprint"] or not access.may_read(username, path, override):
                return entry
            files[file_id] = file
        sources = []
        for citation in citations:
            file = files[citation["file_id"]]
            page = citation["page"]
            if type(page) is not int or page < 1:
                return entry
            sources.append(Source(file["id"], file["folder"], file["name"], page))
    except (KeyError, TypeError, ValueError):
        return entry
    return HistoryEntry(entry.id, entry.asked_at, entry.question, "answered", row["answer"], False, sources)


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
    rules_valid: bool
    rules_error: str | None


@dataclass
class AccessUser:
    username: str
    roles: list[str]
    employee_folder: str | None
    full_name: str | None


@dataclass
class AccessFolder:
    folder: str
    read_from: str | None
    read_grants: list[str]
    readers: list[str]
    add_from: str | None
    add_grants: list[str]
    adders: list[str]
    created_by: str | None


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
class MapSubfolder:
    folder: str
    files: int
    readers: list[str] | None


@dataclass
class MapFolder:
    folder: str
    files: int
    readers: list[str] | None
    subfolders: list[MapSubfolder]


@dataclass
class MyAccessMap:
    """D87: employees get only folders holding a file they may read (no locked names or counts)."""
    admin: bool
    lit: list[MapFolder]


@dataclass
class UploadFolder:
    folder: str
    everyone: bool
    readers: list[str]
    readers_vary: bool
    personal_owner: str | None
    file_count: int
    total_files: int
    last_added_at: str | None
    created: bool
    can_edit_access: bool
    can_delete: bool


@dataclass
class UploadAudience:
    can_add: bool
    everyone: bool
    readers: list[str]
    rule_folder: str | None
    override: bool
    usernames: list[str]


@dataclass
class FileEntry:
    file_id: int
    folder: str
    name: str
    status: str
    reason: str | None
    has_override: bool
    size_bytes: int | None
    added_at: str | None
    added_by: str | None


@dataclass
class FileSearchResult(FileEntry):
    view_only: bool


@dataclass
class IndexedFile:
    file_id: int
    folder: str
    name: str
    status: Literal["ready", "unreadable"]
    reason: str | None


@dataclass
class MoveFileBody:
    __pydantic_config__ = {"extra": "forbid"}
    folder: str
    confirm_everyone: StrictBool = False


@dataclass
class CreateFolderBody:
    __pydantic_config__ = {"extra": "forbid"}
    folder: str
    # Only for a top-level folder (D82); a subfolder inherits its readers.
    readers: list[str] | None = None
    everyone: StrictBool | None = None
    adders: list[str] | None = None


@dataclass
class FolderAccessBody:
    __pydantic_config__ = {"extra": "forbid"}
    readers: list[str]
    everyone: StrictBool
    adders: list[str]


@dataclass
class FolderAccess:
    folder: str
    created_by: str
    readers: list[str]
    everyone: bool
    adders: list[str]


@dataclass
class FolderPerson:
    username: str
    full_name: str | None
    can_add: bool


# Starts with a letter or digit; ".." is refused in add_user (D83).
Username = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{1,31}$")]
Password = Annotated[str, StringConstraints(max_length=200)]


@dataclass
class NewUserBody:
    __pydantic_config__ = {"extra": "forbid"}
    username: Username
    full_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
    roles: Annotated[list[str], Body(min_length=1, max_length=20)]
    employee_folder: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None
    password: Password


@dataclass
class ResetPasswordBody:
    __pydantic_config__ = {"extra": "forbid"}
    password: Password


@dataclass
class ChangePasswordBody:
    __pydantic_config__ = {"extra": "forbid"}
    current_password: Password
    new_password: Password


@dataclass
class UsersPage:
    users: list[AccessUser]
    roles: list[str]


@dataclass
class MovedFile(FileEntry):
    audience: UploadAudience


@dataclass
class ConflictDetail:
    detail: str
    code: Literal["exists", "confirm_everyone"] | None = None


class UploadConflict(HTTPException):
    def __init__(self, code, detail):
        super().__init__(409, detail)
        self.code = code


@dataclass
class OverrideBody:
    __pydantic_config__ = {"extra": "forbid"}
    grants: list[str]


@dataclass
class FolderChange:
    folder: str
    readers_before: list[str]
    readers_after: list[str]
    adders_before: list[str]
    adders_after: list[str]


@dataclass
class FileChange:
    file_id: int
    folder: str
    name: str
    readers_before: list[str]
    readers_after: list[str]


@dataclass
class RulesReport:
    ok: bool
    error: str | None
    folders: list[FolderChange]
    files: list[FileChange]


@dataclass
class AuditFile:
    file_id: int
    folder: str
    name: str


@dataclass
class AuditEntry:
    id: int
    occurred_at: str
    username: str
    action: str
    file_id: int | None
    folder: str | None
    name: str | None
    new_folder: str | None
    question: str | None
    personal: bool | None
    sent_files: list[AuditFile] | None
    cited_files: list[AuditFile] | None
    scope_file_count: int | None
    excluded_chunk_count: int | None
    below_floor_count: int | None
    outcome: str | None
    details: dict[str, object] | None


@dataclass
class AuditPage:
    entries: list[AuditEntry]
    next_before: int | None


@dataclass
class AuditClearBody:
    __pydantic_config__ = {"extra": "forbid"}
    up_to_id: Annotated[int, Body(ge=1)]


@dataclass
class AuditClearResult:
    deleted: int


def _csv_cell(value):
    text = "" if value is None else str(value)
    # Spreadsheets run cells that start with these characters as formulas, also after a tab,
    # a line break, a no-break space or other leading white space, and in their fullwidth forms
    # (＝＋－＠), which NFKC folds to the plain signs.
    risky = (text[:1] in ("\t", "\r", "\n", "\u00a0")
             or unicodedata.normalize("NFKC", text).lstrip()[:1] in ("=", "+", "-", "@"))
    return "'" + text if risky else text


def _audit_csv(entries):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["occurred_at", "user", "action", "folder", "file", "question", "details"])
    for entry in entries:
        folder = entry["folder"]
        if entry["new_folder"]:
            folder = f"{folder} -> {entry['new_folder']}"
        details = ({"outcome": entry["outcome"]} if entry["outcome"] else {}) | (entry["details"] or {})
        # The Audit table shows question text for question rows only; the export matches it.
        question = entry["question"] if entry["action"] == "question" else None
        writer.writerow([_csv_cell(value) for value in (
            entry["occurred_at"], entry["username"], entry["action"], folder, entry["name"], question,
            json.dumps(details, ensure_ascii=False, separators=(",", ":")) if details else "")])
    return out.getvalue()


_DAY = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


def _export_bound(value, end):
    """(UTC instant, YYYY-MM-DD label) for an export bound, or None if invalid.

    A date means a whole UTC day (its start, or its last microsecond for the end); a timestamp
    must carry a time zone and is used as given.
    """
    try:
        if re.fullmatch(_DAY, value):
            day = date.fromisoformat(value)
            moment = datetime.combine(day, datetime.min.time(), UTC)
            if end:
                moment += timedelta(days=1, microseconds=-1)
            return moment, day.isoformat()
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None or not re.fullmatch(r"[0-9T:.+\-Z]+", value):
        return None
    moment = moment.astimezone(UTC)
    return moment, moment.date().isoformat()


def _lost_grants_message(username, lost, file_name):
    parts = []
    if f"user:{username}" in lost:
        parts.append(f"{username} is named in {file_name} for: {', '.join(lost[f'user:{username}'])}.")
    for grant, folders in lost.items():
        if grant.startswith("role:"):
            parts.append(f"{username} is the last account with {grant}, which {file_name} grants for: "
                         f"{', '.join(folders)}.")
    return " ".join(parts + ["Remove those grants and reload rules first."])


def _access_file(row, usernames):
    path = f"{row['folder']}/{row['name']}"
    return AccessFile(row["file_id"], row["folder"], row["name"], row["status"],
                      row["override"],
                      [name for name in usernames if access.may_read(name, path, row["override"])])


def _access_map():
    users = access.users_snapshot()
    names = [item["username"] for item in users]
    files = store.access_files()
    folders = set()
    for path in access.rule_folders() + [row["folder"] for row in files] + list(store.created_folders()):
        parts = path.split("/")
        folders.update("/".join(parts[:n]) for n in range(1, len(parts) + 1))
    entries = []
    for folder in sorted(folders):
        read_from, read_grants, readers = access.rule_for(folder, "read")
        add_from, add_grants, adders = access.rule_for(folder, "add")
        entries.append(AccessFolder(folder, read_from, read_grants, readers,
                                    add_from, add_grants, adders, access.created_by(folder)))
    return AccessMap([AccessUser(**item) for item in users], entries,
                     [_access_file(row, names) for row in files])


def _my_access_map(user):
    """Top-level folders and their direct subfolders, with file counts in each subtree (D87).

    Employees: only folders that hold at least one ready file they may read, counting those files.
    Admin: every top-level folder from rules, files and created folders, counting every file, with the
    accounts that may read a file placed there (folder rules; per-file overrides are on the Access page).
    """
    admin = "Admin" in user.roles
    if admin:
        rows = store.access_files()
        paths = set(access.rule_folders()) | store.created_folders().keys() | {row["folder"] for row in rows}
        names = [item["username"] for item in access.users_snapshot()]
    else:
        rows = [row for row in store.ready_files()
                if access.may_read(user.username, f"{row['folder']}/{row['name']}", row["override"])]
        paths = {row["folder"] for row in rows}
    tops, subs = {}, {}
    for path in paths:
        parts = path.split("/")
        tops.setdefault(parts[0], 0)
        if len(parts) > 1:
            subs.setdefault("/".join(parts[:2]), 0)
    for row in rows:
        parts = row["folder"].split("/")
        tops[parts[0]] += 1
        if len(parts) > 1:
            subs["/".join(parts[:2])] += 1

    def readers(folder):
        return [name for name in names if access.may_read(name, f"{folder}/probe.pdf")] if admin else None

    return MyAccessMap(admin, [
        MapFolder(top, count, readers(top),
                  [MapSubfolder(sub, subs[sub], readers(sub)) for sub in sorted(subs) if sub.split("/")[0] == top])
        for top, count in sorted(tops.items(), key=lambda item: item[0].casefold())])


def _rules_report(before, after):
    old_folders = {row.folder: row for row in before.folders}
    new_folders = {row.folder: row for row in after.folders}
    folders = []
    for folder in sorted(old_folders.keys() | new_folders.keys()):
        old, new = old_folders.get(folder), new_folders.get(folder)
        readers_before, readers_after = old.readers if old else [], new.readers if new else []
        adders_before, adders_after = old.adders if old else [], new.adders if new else []
        if readers_before != readers_after or adders_before != adders_after:
            folders.append(FolderChange(folder, readers_before, readers_after,
                                        adders_before, adders_after))
    old_files = {row.file_id: row for row in before.files}
    files = [FileChange(row.file_id, row.folder, row.name, old_files[row.file_id].readers,
                        row.readers) for row in after.files
             if old_files[row.file_id].readers != row.readers]
    return RulesReport(True, None, folders, files)


def _valid_rules(state):
    if not state.rules_valid:
        raise HTTPException(409, "Folder rules are invalid. Reload a valid file first.")


@contextmanager
def _file_operation(request, *, duplicate_detail="A file with that name already exists. Use Replace."):
    with shared_lock:
        _valid_rules(request.app.state)
        try:
            yield
        except (store.FileNameExists, store.FolderExists):
            raise UploadConflict("exists", duplicate_detail) from None
        except store.FileMissing:
            raise HTTPException(404, "File not found") from None
        except store.StoreError:
            raise HTTPException(503, "Catalog unavailable") from None
        except EmbeddingError:
            raise HTTPException(503, "PDF indexing is unavailable") from None


def _folder_audience(username, folder):
    rule_folder, grants, readers = access.rule_for(folder, "read")
    # A file inside the folder decides who can read it; may_read already excludes admins.
    probe = folder + "/probe.pdf"
    usernames = [user["username"] for user in access.users_snapshot() if access.may_read(user["username"], probe)]
    return UploadAudience(access.may_add(username, folder), "everyone" in grants, readers, rule_folder, False,
                          usernames)


def _addable_folders(username, files, created_folders):
    candidates = set(access.rule_folders()) | created_folders.keys()
    for row in files:
        # A file the asker cannot read must not reveal its folder's name (D20).
        if not access.may_read(username, f"{row['folder']}/{row['name']}", row["override"]):
            continue
        folder = row["folder"]
        while folder:
            candidates.add(folder)
            folder = folder.rpartition("/")[0]
    return sorted(folder for folder in candidates if access.may_add(username, folder))


def _upload_folder(username, folder, files, created_at, addable_folders=()):
    audience = _folder_audience(username, folder)
    # Counts and dates only include files the asker may read (D80), so an add-only folder
    # does not reveal how many files others put there.
    readable = [row for row in files
                if (row["folder"] == folder or row["folder"].startswith(folder + "/"))
                and access.may_read(username, f"{row['folder']}/{row['name']}", row["override"])]
    direct = [row for row in readable if row["folder"] == folder]
    last_added_at = max((row["added_at"] for row in readable if row["added_at"] is not None),
                        default=created_at)
    # Only readable files and listed upload destinations may affect the flag (D94).
    usernames = [user["username"] for user in access.users_snapshot()]
    readers_vary = any(access.rule_for(child, "read")[2] != audience.readers
                       for child in addable_folders if child.startswith(folder + "/")) or any(
        _access_file(row, usernames).readers != audience.readers for row in readable)
    return UploadFolder(folder, audience.everyone, audience.readers, readers_vary, access.personal_owner(folder + "/x"),
                        len(direct), len(readable), last_added_at, created_at is not None,
                        access.created_by(folder) == username,
                        created_at is not None and (access.created_by(folder) == username or
                                                       "/" in folder and folder not in access.rule_folders()))


def _check_people(names, allowed, label):
    if len(names) > 500 or len(set(names)) != len(names) or any(name not in allowed for name in names):
        raise HTTPException(422, f"Unknown {label}: choose from the list.")


def _check_folder_people(readers, adders, creator):
    users = [user["username"] for user in access.users_snapshot() if not access.is_admin(user["username"])]
    _check_people(readers, set(users), "reader")
    _check_people(adders, {name for name in users if access.has_add_grant(name)} | {creator}, "adder")


def _refresh_folder_rules(state):
    # Readers are checked at question time, so the new lists apply to the very next request.
    try:
        access.set_catalog_rules(store.top_folder_rules())
    except (store.StoreError, access.SettingsError):
        access.invalidate_rules()
        state.rules_valid = False
        state.rules_error = "Catalog unavailable"
        raise HTTPException(503, "Catalog unavailable") from None


def _top_folder_access(folder, user):
    # The same 404 for a folder that does not exist and one that is not yours, so nobody can
    # learn which folders exist or who reads them (D82).
    creator = access.created_by(folder)
    if creator is None or "/" in folder or (user.username != creator and "Admin" not in user.roles):
        raise HTTPException(404, "Folder not found")
    row = next(row for row in store.top_folder_rules() if row["path"] == folder)
    return FolderAccess(folder, creator, row["readers"], row["everyone"], row["adders"])


USERNAME_RULE = ("Usernames use 2 to 32 lowercase letters, digits, _, . or -, start with a letter or digit "
                 "and have no two dots in a row.")


def _check_new_password(password):
    # Messages name the rule only; the password itself is never echoed or logged.
    if len(password) < 12:
        raise HTTPException(422, "Use at least 12 characters.")
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(422, "Use at most 72 bytes.")


def _employee_folder(value):
    if not value:
        return None
    name = value.removeprefix("HR/Payslips/")
    if "/" in name:
        raise HTTPException(422, "Enter the employee folder name, for example Kiran.")
    validate_name(name)
    return name


def _audit_account(username, action, target):
    try:
        store.record_user_action(username, action, target)
    except store.AuditError:
        raise HTTPException(503, store.AUDIT_FAILURE) from None


def _refresh_users(state):
    # Account changes rebuild rule members from the loaded rules; the rules file is not re-read.
    if not state.rules_valid:
        return
    try:
        access.set_users(accounts.all_users())
    except (access.SettingsError, accounts.AccountsError) as error:
        access.invalidate_rules()
        state.rules_valid = False
        state.rules_error = str(error)


def _file_entry(row):
    return FileEntry(row["file_id"], row["folder"], row["name"], row["status"], row["error"],
                     row["override"] is not None, row["size_bytes"], row["added_at"], row["added_by"])


def _file_audience(username, folder, file_id):
    # Only for folders the caller may add to; the same 403 whether the folder exists or not (D82).
    if not access.may_add(username, folder):
        raise HTTPException(403, "Adding files to this folder is not allowed")
    audience = _folder_audience(username, folder)
    if file_id is not None:
        _editable_file(file_id, username)
        file = _current_access_file(file_id, folder=folder)
        if file.override is not None:
            return UploadAudience(audience.can_add, "everyone" in file.override, file.readers, None, True,
                                  file.readers)
    return audience


def _confirm_audience(audience, confirmed):
    if audience.everyone and not confirmed:
        raise UploadConflict("confirm_everyone", "Confirm that everyone can read this folder.")


def _override_of(file_id):
    row = next((row for row in store.access_files() if row["file_id"] == file_id), None)
    return None if row is None else row["override"]


def _editable_file(file_id, username):
    # Add rights on the folder and read rights on the file (D20); the same 404 otherwise, so an
    # add-only account learns nothing about files it may not read.
    row = store.file_record(file_id)
    if not access.may_change(username, f"{row['folder']}/{row['name']}", _override_of(file_id)):
        raise HTTPException(404, "File not found")
    return row


def _indexed_file(file_id):
    row = store.file_record(file_id)
    if row["status"] not in {"ready", "unreadable"}:
        raise HTTPException(503, "PDF indexing is unavailable")
    return IndexedFile(file_id, row["folder"], row["name"], row["status"], row["error"])


def _admin_store_error(error):
    if isinstance(error, store.FileMissing):
        return HTTPException(404, "File not found")
    if isinstance(error, store.OverrideMissing):
        return HTTPException(404, "No override")
    return HTTPException(503, "Catalog unavailable")


def _current_access_file(file_id, *, folder=None):
    row = next((row for row in store.access_files() if row["file_id"] == file_id), None)
    if row is None:
        raise store.FileMissing("File operation refused")
    if folder is not None:
        row["folder"] = folder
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


def require_uploader(request: Request, user: Identity = Depends(current_user)) -> Identity:
    if "Admin" in user.roles:
        raise HTTPException(403, "Admin accounts cannot manage uploads")
    with shared_lock:
        _valid_rules(request.app.state)
    return user


def require_replace_target(file_id: int, request: Request, user: Identity = Depends(require_uploader)):
    # Authorize before reading the upload, then recheck under the lock when saving.
    with _file_operation(request):
        _editable_file(file_id, user.username)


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
    checked_hash = accounts.verified_password_hash(username, password)
    with state.login_lock:
        now = monotonic()
        count = _failure_count(state.failures, username, now)
        session = accounts.create_session(username, checked_hash) if checked_hash is not None else None
        if session is None:
            state.failures[username] = (count + 1, now)
            raise HTTPException(401, "Invalid username or password")
        state.failures.pop(username, None)
    cookie, csrf = session
    response.set_cookie("rv_session", cookie, httponly=True, samesite="strict", path="/")
    return Identity(username, accounts.get_user(username)["roles"], csrf)


def create_app(embedder, rules_path, model=None, *, static_dir=None):
    if model is None:
        model = OllamaModel(model=load_settings().model)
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
                app.state.rules_valid = True
                app.state.rules_error = None
                app.state.max_upload_bytes = settings.max_upload_bytes
                app.state.excerpts = settings.excerpts
                app.state.model_name = getattr(model, "model", settings.model)
                store.ensure_catalog()
                store.delete_orphan_history(users)
                access.set_catalog_rules(store.top_folder_rules())
                index.check_dimension(embedder.dimension)
                app.state.reconcile_report = reconcile(embedder)
                store.mark_unfinished_questions_stopped()
                store.mark_unfinished_leak_runs_stopped()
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
            try:
                yield
            finally:
                await app.state.leak_checks.stop_running()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None,
                  telemetry={"auto_configure": False}, dependencies=[Depends(protect_changes)])
    app.state.startup = startup
    app.state.answer_queue = AnswerQueue()
    checks = app.state.leak_checks = leak_check.LeakChecks(app.state.answer_queue, embedder, model)
    history_cleared = {}

    def join_answer_queue():
        queue = app.state.answer_queue
        try:
            return queue, queue.join()
        except QueueStopped:
            raise HTTPException(503, STOPPED) from None
        except QueueBusy:
            raise HTTPException(503, BUSY) from None

    busy_response = {503: {
        "description": BUSY,
        "content": {"application/json": {"schema": {
            "type": "object", "required": ["detail"], "properties": {"detail": {"type": "string"}},
        }}},
    }}

    # Starlette re-raises errors handled by its outer 500 handler to the server.
    # Catch them here so uvicorn never logs the original exception.
    app.add_middleware(SafeErrorsMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        # FastAPI's default validation details can echo submitted credentials.
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    @app.exception_handler(UploadConflict)
    async def upload_conflict(request, error):
        return JSONResponse({"code": error.code, "detail": error.detail}, status_code=409)

    app.post("/api/login")(login)

    @app.get("/api/me")
    def me(user: Identity = Depends(current_user)) -> Identity:
        return user

    @app.get("/api/me/access-map")
    def my_access_map(user: Identity = Depends(current_user)) -> MyAccessMap:
        with shared_lock:
            try:
                return _my_access_map(user)
            except store.StoreError:
                raise HTTPException(503, "Catalog unavailable") from None

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        accounts.delete_session(request.cookies["rv_session"])
        response.delete_cookie("rv_session", path="/", httponly=True, samesite="strict")
        return {"status": "ok"}

    @app.post("/api/search")
    def find(body: SearchQuestion, user: Identity = Depends(current_user)) -> SearchResults:
        can_ask(user)
        personal = search.is_personal(body.question)
        try:
            hits = search.audited_search(user.username, body.question, embedder,
                                         personal, answers.RELEVANCE_FLOOR)
        except EmbeddingError:
            raise HTTPException(503, "Search is unavailable") from None
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        return SearchResults(personal, [SearchHit(**hit) for hit in hits])

    def begin_question(request, question, personal, *, stream=False):
        with shared_lock:
            # Serialize acceptance with account removal and username reuse.
            user = current_user(request)
            can_ask(user)
            created = accounts.account_created(user.username)
            if created is None:
                raise HTTPException(401, "Login required")
            save_history = stream and request.scope["rightview.ask_order"] > history_cleared.get(user.username, 0)
            row_id = store.begin_question(user.username, question, personal, save_history=save_history)
            return row_id, user.username, created

    @app.post("/api/ask", responses=busy_response)
    async def ask(body: SearchQuestion, request: Request, user: Identity = Depends(current_user)) -> Answer:
        can_ask(user)
        question = body.question
        personal = search.is_personal(question)
        queue, ticket = join_answer_queue()
        try:
            row_id, username, created = await to_thread.run_sync(begin_question, request, question, personal)
            try:
                async for _ in queue.positions(ticket):
                    pass
            except QueueStopped:
                await answer_stream.stop_question(row_id)
                raise HTTPException(503, STOPPED) from None
            except QueueBusy:
                await to_thread.run_sync(partial(
                    store.finish_question, row_id, "failed", sent_files=None, cited_files=[],
                    scope_file_count=None, excluded_chunk_count=None, below_floor_count=None))
                raise HTTPException(503, BUSY) from None
            except get_cancelled_exc_class():
                await answer_stream.stop_question(row_id)
                raise
            ticket.running_json = True
            return await to_thread.run_sync(partial(
                answers.answer, username, question, embedder, model, personal,
                excerpts=app.state.excerpts, row_id=row_id, created=created))
        except EmbeddingError:
            raise HTTPException(503, "Search is unavailable") from None
        except ModelError:
            raise HTTPException(503, MODEL_FAILURE) from None
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        finally:
            queue.leave(ticket)

    @app.post("/api/ask/stream", response_class=StreamingResponse,
              responses={200: {"content": {"text/event-stream": {}}, "headers": {
                  "X-History-Id": {"schema": {"type": "integer"}, "description": "Saved question ID"},
              }}, **busy_response})
    async def ask_stream(body: SearchQuestion, request: Request, user: Identity = Depends(current_user)):
        can_ask(user)
        question = body.question
        personal = search.is_personal(question)
        queue, ticket = join_answer_queue()
        row_id = None
        try:
            row_id, username, created = await to_thread.run_sync(partial(
                begin_question, request, question, personal, stream=True))
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        finally:
            if row_id is None:
                queue.leave(ticket)
        return answer_stream.response(queue, ticket, row_id, username, created, question, personal, embedder, model,
                                      excerpts=app.state.excerpts)

    @app.get("/api/history")
    def history(request: Request, before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None) -> HistoryPage:
        with shared_lock:
            user = current_user(request)
            can_ask(user)
            try:
                rows, has_more = store.read_history(user.username, before)
            except store.StoreError:
                raise HTTPException(503, "History is unavailable") from None
            ready = None
            if app.state.rules_valid:
                try:
                    ready = {row["id"]: row for row in store.ready_files()} if any(
                        row["status"] == "answered" for row in rows) else {}
                except (store.StoreError, ValueError, TypeError):
                    pass
            return HistoryPage(user.username, [_history_entry(row, user.username, ready) for row in rows], has_more)

    def remove_history(request, entry_id=None):
        with shared_lock:
            user = current_user(request)
            can_ask(user)
            try:
                deleted = store.delete_history(user.username, entry_id)
            except store.StoreError:
                raise HTTPException(503, "History is unavailable") from None
            if entry_id is None:
                history_cleared[user.username] = next(_history_order)
            elif not deleted:
                raise HTTPException(404, "Question not found")
        return {"status": "ok"}

    @app.delete("/api/history/{entry_id}")
    def delete_history_entry(entry_id: Annotated[int, PathParameter(ge=1, le=2**63 - 1)],
                             request: Request) -> dict[str, str]:
        return remove_history(request, entry_id)

    @app.delete("/api/history")
    def clear_history(request: Request) -> dict[str, str]:
        return remove_history(request)

    @app.get("/api/upload/folders")
    def upload_folders(request: Request, user: Identity = Depends(require_uploader)) -> list[UploadFolder]:
        with _file_operation(request):
            files = store.access_files()
            created = store.created_folders()
            folders = _addable_folders(user.username, files, created)
            return [_upload_folder(user.username, folder, files, created.get(folder), folders) for folder in folders]

    @app.post("/api/folders", status_code=201, responses={409: {"model": ConflictDetail}})
    def create_folder(body: CreateFolderBody, request: Request,
                      user: Identity = Depends(require_uploader)) -> UploadFolder:
        with _file_operation(request, duplicate_detail="That folder already exists."):
            folder = body.folder
            validate_folder(folder)
            if "/" in folder:
                if body.readers is not None or body.everyone is not None or body.adders is not None:
                    raise HTTPException(422, "Only a top-level folder can have its own readers.")
                if not access.may_add(user.username, folder):
                    raise HTTPException(403, "Adding folders here is not allowed")
                files = store.access_files()
                folders = _addable_folders(user.username, files, store.created_folders())
                created_at = store.create_folder(user.username, folder)
                return _upload_folder(user.username, folder, files, created_at, folders)
            validate_top_name(folder)
            if folder != folder.strip():
                raise HTTPException(422, "Folder names cannot start or end with a space.")
            if not access.has_add_grant(user.username):
                raise HTTPException(403, "Adding folders here is not allowed")
            readers, adders = body.readers or [], body.adders or []
            _check_folder_people(readers, adders, user.username)
            created_at = store.create_top_folder(user.username, folder, readers, bool(body.everyone), adders)
            _refresh_folder_rules(request.app.state)
            return _upload_folder(user.username, folder, [], created_at)

    @app.delete("/api/folders/{folder:path}", responses={409: {"model": ConflictDetail}})
    def delete_folder(folder: str, request: Request, user: Identity = Depends(current_user)) -> dict[str, str]:
        with _file_operation(request, duplicate_detail="Move or delete everything in this folder first."):
            # The same 404 for a folder that does not exist and one the caller may not change (D91).
            creator = access.created_by(folder)
            allowed = ("Admin" in user.roles or user.username == creator) if creator is not None \
                else access.may_add(user.username, folder)
            claimed = creator is None and folder in access.rule_folders()  # folder_rules.yaml owns it now
            if not allowed or claimed or folder not in store.created_folders():
                raise HTTPException(404, "Folder not found")
            store.delete_folder(user.username, folder)
            if creator is not None:
                _refresh_folder_rules(request.app.state)
            return {"deleted": folder}

    @app.get("/api/upload/people")
    def folder_people(request: Request, user: Identity = Depends(current_user)) -> list[FolderPerson]:
        with _file_operation(request):
            if "Admin" not in user.roles and not access.has_add_grant(user.username):
                raise HTTPException(403, "Only people who can add files can choose readers")
            return [FolderPerson(item["username"], item["full_name"], access.has_add_grant(item["username"]))
                    for item in access.users_snapshot() if not access.is_admin(item["username"])]

    @app.get("/api/upload/folder-access")
    def folder_access(folder: str, request: Request, user: Identity = Depends(current_user)) -> FolderAccess:
        with _file_operation(request):
            return _top_folder_access(folder, user)

    @app.patch("/api/folders/{folder}")
    def edit_folder_access(folder: str, body: FolderAccessBody, request: Request,
                           user: Identity = Depends(current_user)) -> FolderAccess:
        with _file_operation(request):
            current = _top_folder_access(folder, user)
            _check_folder_people(body.readers, body.adders, current.created_by)
            store.update_top_folder(user.username, folder, body.readers, body.everyone, body.adders)
            _refresh_folder_rules(request.app.state)
            return _top_folder_access(folder, user)

    @app.get("/api/upload/audience")
    def upload_audience(folder: str, request: Request, file_id: int | None = None, user: Identity = Depends(require_uploader)) -> UploadAudience:
        with _file_operation(request):
            validate_folder(folder)
            return _file_audience(user.username, folder, file_id)

    def save_pdf(request, username, folder, name, confirmed, data):
        with _file_operation(request):
            audience = _folder_audience(username, folder)
            if not audience.can_add:
                raise HTTPException(403, "Adding files to this folder is not allowed")
            _confirm_audience(audience, confirmed)
            return _indexed_file(pipeline.add(username, folder, name, data, embedder))

    @app.post("/api/files", status_code=201, openapi_extra=multipart_schema(adding=True),
              responses={409: {"model": ConflictDetail}})
    async def upload_file(request: Request, user: Identity = Depends(require_uploader)) -> IndexedFile:
        async with upload_form(request, adding=True) as (fields, file):
            folder = fields.get("folder")
            confirmed = fields.get("confirm_everyone", "false")
            if not isinstance(folder, str) or confirmed not in ("true", "false"):
                raise HTTPException(422, "Invalid request")
            validate_folder(folder)
            data = await read_pdf(file)
        return await to_thread.run_sync(save_pdf, request, user.username, folder, file.filename,
                                        confirmed == "true", data)

    @app.get("/api/files")
    def list_files(request: Request, user: Identity = Depends(require_uploader)) -> list[FileEntry]:
        with _file_operation(request):
            return [_file_entry(row) for row in store.access_files()
                    if access.may_change(user.username, f"{row['folder']}/{row['name']}", row["override"])]

    @app.get("/api/files/search")
    def search_files(request: Request, q: Annotated[str, StringConstraints(strip_whitespace=True,
                     min_length=2, max_length=100), Query()],
                     user: Identity = Depends(require_uploader)) -> list[FileSearchResult]:
        with _file_operation(request):
            username = user.username
            files = store.access_files()
            if not _addable_folders(username, files, store.created_folders()):
                raise HTTPException(403, "Search is for people who can add files")
            term = q.casefold()
            matches = []
            for row in files:
                folder, name = row["folder"], row["name"]
                path = f"{folder}/{name}"
                if (access.may_read(username, path, row["override"])
                        and any(term in value.casefold() for value in (name, folder, row["added_by"] or ""))):
                    matches.append((path, row))
            matches.sort(key=lambda match: match[0])
            matches.sort(key=lambda match: match[1]["added_at"] or "", reverse=True)
            return [FileSearchResult(**asdict(_file_entry(row)),
                                     view_only=not access.may_change(username, path, row["override"]))
                    for path, row in matches[:50]]

    def replace_pdf(request, file_id, username, name, data):
        with _file_operation(request, duplicate_detail="A file with that name already exists in this folder."):
            _editable_file(file_id, username)
            pipeline.replace(username, file_id, data, embedder, name=name)
            return _indexed_file(file_id)

    @app.post("/api/files/{file_id}/replace", openapi_extra=multipart_schema(adding=False),
              dependencies=[Depends(require_replace_target)], responses={409: {"model": ConflictDetail}})
    async def replace_file(file_id: int, request: Request, user: Identity = Depends(require_uploader)) -> IndexedFile:
        async with upload_form(request, adding=False) as (_, file):
            data = await read_pdf(file)
        return await to_thread.run_sync(replace_pdf, request, file_id, user.username, file.filename, data)

    @app.delete("/api/files/{file_id}")
    def delete_file(file_id: int, request: Request, user: Identity = Depends(require_uploader)) -> dict[str, str]:
        with _file_operation(request):
            _editable_file(file_id, user.username)
            pipeline.delete(user.username, file_id)
            return {"status": "ok"}

    @app.post("/api/files/{file_id}/move", responses={409: {"model": ConflictDetail}})
    def move_file(file_id: int, body: MoveFileBody, request: Request,
                  user: Identity = Depends(require_uploader)) -> MovedFile:
        with _file_operation(request):
            row = _editable_file(file_id, user.username)
            validate_folder(body.folder)
            if not access.may_move(user.username, row["folder"], body.folder):
                raise HTTPException(403, "Moving files to this folder is not allowed")
            audience = _file_audience(user.username, body.folder, file_id)
            _confirm_audience(audience, body.confirm_everyone)
            pipeline.move(user.username, file_id, body.folder, embedder)
            moved = _current_access_file(file_id)
            has_override = moved.override is not None
            return MovedFile(file_id, moved.folder, moved.name, moved.status, row["error"], has_override,
                             row["size_bytes"], row["added_at"], row["added_by"], audience)

    @app.get("/api/admin/users")
    def list_users(user: Identity = Depends(require_admin)) -> UsersPage:
        # From the accounts database, so the page works even while the folder rules are invalid.
        with shared_lock:
            users = accounts.all_users()
            held = {role for info in users.values() for role in info["roles"]}
            return UsersPage([AccessUser(name, info["roles"], info["employee_folder"], info["full_name"])
                              for name, info in sorted(users.items())],
                             sorted(held | access.rule_roles()))

    @app.post("/api/admin/users", status_code=201)
    def add_user(body: NewUserBody, user: Identity = Depends(require_admin)) -> AccessUser:
        if ".." in body.username:
            raise HTTPException(422, USERNAME_RULE)
        _check_new_password(body.password)
        roles = body.roles
        if (len(set(roles)) != len(roles)
                or not all(re.fullmatch(accounts.ROLE_NAME, role) for role in roles)):
            raise HTTPException(422, "Role names use letters, digits, spaces, _ or - and start with a letter.")
        if "Admin" in roles and len(roles) > 1:
            raise HTTPException(422, "Admin must be the only role.")
        folder = _employee_folder(body.employee_folder)
        full_name = body.full_name or None
        with shared_lock:
            if accounts.get_user(body.username) is not None:
                raise HTTPException(409, "That username is already taken.")
            try:
                cleaned = store.remove_account(user.username, body.username)
            except store.StoreError:
                raise HTTPException(503, "Catalog unavailable") from None
            if cleaned and app.state.rules_valid:
                _refresh_folder_rules(app.state)
            try:
                accounts.create_user(body.username, body.password, roles, folder, full_name=full_name)
            except accounts.AccountsError:
                raise HTTPException(409, "That username is already taken.") from None
            _refresh_users(app.state)
            _audit_account(user.username, "user_add", body.username)
            return AccessUser(body.username, roles, folder, full_name)

    @app.delete("/api/admin/users/{username}")
    def remove_user(username: str, user: Identity = Depends(require_admin)) -> dict[str, str]:
        with shared_lock:
            if username == user.username:
                raise HTTPException(409, "You cannot remove your own account.")
            if accounts.get_user(username) is None:
                raise HTTPException(404, "User not found")
            # A rules file grant would pass to any later account with the same name, and removing
            # the account would make the rules invalid for everyone, so refuse and change nothing (D83).
            # The same for a role only this account holds: the grant would become unknown.
            users = accounts.all_users()
            lost = access.rules_file_grants_lost(username, users, rules_path)
            if lost:
                raise HTTPException(409, _lost_grants_message(username, lost, Path(rules_path).name))
            # The same for a file override granting a role only this account holds: a later account
            # with that role would get the file back.
            roles = access.lost_role_grants(username, users)
            overridden = {}
            for row in store.access_files():
                for grant in row["override"] or ():
                    if grant in roles:
                        overridden.setdefault(grant, []).append(f"{row['folder']}/{row['name']}")
            if overridden:
                raise HTTPException(409, " ".join(
                    [f"{username} is the last account with {grant}, which file overrides grant for: "
                     f"{', '.join(sorted(paths))}." for grant, paths in sorted(overridden.items())]
                    + ["Change those overrides first."]))
            try:
                store.remove_account(user.username, username,
                                     lambda: accounts.remove_user(username, user.username))
            except accounts.LastAdmin as error:
                raise HTTPException(409, str(error)) from None
            except ValueError as error:
                if isinstance(error, store.StoreError):
                    raise HTTPException(503, "Catalog unavailable") from None
                raise HTTPException(404, "User not found") from None
            _refresh_users(app.state)
            if app.state.rules_valid:
                _refresh_folder_rules(app.state)
            return {"status": "ok"}

    @app.post("/api/admin/users/{username}/password")
    def reset_password(username: str, body: ResetPasswordBody, request: Request,
                       user: Identity = Depends(require_admin)) -> dict[str, str]:
        _check_new_password(body.password)
        keep = request.cookies.get("rv_session") if username == user.username else None
        with shared_lock:
            try:
                accounts.set_password(username, body.password, keep_session=keep)
            except ValueError:
                raise HTTPException(404, "User not found") from None
            _audit_account(user.username, "password_reset", username)
            return {"status": "ok"}

    @app.post("/api/me/password")
    def change_password(body: ChangePasswordBody, request: Request,
                        user: Identity = Depends(current_user)) -> dict[str, str]:
        state = request.app.state
        key = "password:" + user.username
        with state.login_lock:
            _failure_count(state.failures, key, monotonic())
        _check_new_password(body.new_password)
        checked_hash = accounts.verified_password_hash(user.username, body.current_password)
        if checked_hash is not None:
            with shared_lock:
                if accounts.set_password(user.username, body.new_password, checked_hash=checked_hash,
                                         keep_session=request.cookies.get("rv_session")):
                    with state.login_lock:
                        state.failures.pop(key, None)
                    _audit_account(user.username, "password_change", user.username)
                    return {"status": "ok"}
        with state.login_lock:
            now = monotonic()
            state.failures[key] = (_failure_count(state.failures, key, now) + 1, now)
        raise HTTPException(400, "Your current password is not right.")

    @app.get("/api/admin/status")
    def status(user: Identity = Depends(current_user)) -> AdminStatus:
        if "Admin" not in user.roles:
            raise HTTPException(403, "Admin role required")
        with shared_lock:
            files, problems = _file_status()
            return AdminStatus(app.state.reconcile_report["counts"], files, problems,
                               app.state.rules_valid, app.state.rules_error)

    @app.get("/api/admin/access-map")
    def access_map(user: Identity = Depends(require_admin)) -> AccessMap:
        with shared_lock:
            _valid_rules(app.state)
            try:
                return _access_map()
            except store.StoreError:
                raise HTTPException(503, "Catalog unavailable") from None

    @app.put("/api/admin/files/{file_id}/override")
    def set_file_override(file_id: int, body: OverrideBody,
                          user: Identity = Depends(require_admin)) -> AccessFile:
        with shared_lock:
            _valid_rules(app.state)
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
            _valid_rules(app.state)
            try:
                store.remove_override(user.username, file_id)
                return _current_access_file(file_id)
            except store.StoreError as error:
                raise _admin_store_error(error) from None

    @app.delete("/api/admin/files/{file_id}")
    def remove_file(file_id: int, user: Identity = Depends(require_admin)) -> dict[str, str]:
        with shared_lock:
            _valid_rules(app.state)
            try:
                pipeline.remove(user.username, file_id)
            except store.StoreError as error:
                raise _admin_store_error(error) from None
            return {"status": "ok"}

    @app.post("/api/admin/rules/reload")
    def reload_rules(user: Identity = Depends(require_admin)) -> RulesReport:
        with shared_lock:
            unavailable = False
            try:
                before = _access_map()
                catalog = store.top_folder_rules()
                access.load_rules(rules_path, accounts.all_users(), catalog)
                report = _rules_report(before, _access_map())
            except access.SettingsError as error:
                report = RulesReport(False, str(error), [], [])
            except (store.StoreError, accounts.AccountsError) as error:
                unavailable = True
                detail = "Catalog unavailable" if isinstance(error, store.StoreError) else "Accounts unavailable"
                report = RulesReport(False, detail, [], [])
            if not report.ok:
                access.invalidate_rules()
                app.state.rules_valid = False
                app.state.rules_error = report.error
            try:
                store.record_rules_reload(user.username, report.ok,
                                          [asdict(row) for row in report.folders],
                                          [asdict(row) for row in report.files])
            except store.AuditError:
                access.invalidate_rules()
                app.state.rules_valid = False
                app.state.rules_error = store.AUDIT_FAILURE
                raise HTTPException(503, store.AUDIT_FAILURE) from None
            if report.ok:
                app.state.rules_valid = True
                app.state.rules_error = None
            if unavailable:
                raise HTTPException(503, report.error)
            return report

    @app.get("/api/admin/audit")
    def audit_log(response: Response, before: int | None = Query(default=None, ge=1),
                  limit: int = Query(default=100, ge=1, le=200), action: str | None = None,
                  username: str | None = None,
                  user: Identity = Depends(require_admin)) -> AuditPage:
        response.headers["Cache-Control"] = "no-store"
        if action is not None and action not in store.AUDIT_ACTIONS:
            raise HTTPException(422, "Invalid action", headers={"Cache-Control": "no-store"})
        try:
            entries, next_before = store.read_audit(before, limit, action, username)
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE,
                                headers={"Cache-Control": "no-store"}) from None
        try:
            for entry in entries:
                for field in ("sent_files", "cited_files"):
                    if entry[field] is not None:
                        entry[field] = [AuditFile(**file) for file in entry[field]]
            return AuditPage([AuditEntry(**entry) for entry in entries], next_before)
        except (TypeError, ValueError, KeyError):
            raise HTTPException(503, store.AUDIT_FAILURE,
                                headers={"Cache-Control": "no-store"}) from None

    @app.get("/api/admin/audit/export", response_class=Response,
             responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}})
    def export_audit(start: Annotated[str, Query(max_length=40)], end: Annotated[str, Query(max_length=40)],
                     label_start: Annotated[str | None, Query(pattern=_DAY)] = None,
                     label_end: Annotated[str | None, Query(pattern=_DAY)] = None,
                     user: Identity = Depends(require_admin)):
        headers = {"Cache-Control": "no-store"}
        first, last = _export_bound(start, False), _export_bound(end, True)
        if first is None or last is None:
            raise HTTPException(422, "Use dates (YYYY-MM-DD) or ISO 8601 times with a time zone.", headers=headers)
        if (label_start is None) != (label_end is None):
            raise HTTPException(422, "Give both label dates or neither.", headers=headers)
        if label_start is None:
            label_start, label_end = first[1], last[1]
        if first[0] > last[0] or label_start > label_end:
            raise HTTPException(422, "The start date must be on or before the end date.", headers=headers)
        # Local calendar days may be 366 days plus a daylight-saving hour long.
        if last[0] - first[0] >= timedelta(days=366, hours=1):
            raise HTTPException(422, "Choose at most 366 days.", headers=headers)
        try:
            entries = store.export_audit(user.username, first[0], last[0], label_start, label_end)
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE, headers=headers) from None
        # Only digits and dashes reach the file name.
        headers["Content-Disposition"] = f'attachment; filename="rightview-audit-{label_start}-to-{label_end}.csv"'
        return Response(_audit_csv(entries), media_type="text/csv; charset=utf-8", headers=headers)

    @app.post("/api/admin/audit/clear")
    def clear_audit(body: AuditClearBody, response: Response,
                    user: Identity = Depends(require_admin)) -> AuditClearResult:
        response.headers["Cache-Control"] = "no-store"
        try:
            return AuditClearResult(store.clear_audit(user.username, body.up_to_id))
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE,
                                headers={"Cache-Control": "no-store"}) from None

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/admin/leak-check", responses={202: {"model": leak_check.LeakRun}})
    async def start_leak_check(response: Response, body: leak_check.LeakCheckBody = Body(default_factory=leak_check.LeakCheckBody),
                               user: Identity = Depends(require_admin)) -> leak_check.LeakRun:
        if app.state.answer_queue.closed:
            raise HTTPException(503, STOPPED)
        try:
            run = await checks.start(body.kind, user.username, app.state.model_name, app.state.excerpts)
        except leak_check.LeakCheckConflict as error:
            raise HTTPException(409, str(error)) from None
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        if body.kind == "full":
            response.status_code = 202
        return leak_check.describe_run(run)

    @app.get("/api/admin/leak-check")
    def latest_leak_check(user: Identity = Depends(require_admin)) -> leak_check.LatestLeakRun:
        try:
            row = store.latest_leak_run()
            with shared_lock:
                _, unavailable = leak_check.demo_files()
        except (store.AuditError, store.StoreError, accounts.AccountsError):
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        return leak_check.LatestLeakRun(leak_check.describe_run(row) if row else None, unavailable)

    @app.post("/api/admin/access-test", status_code=202)
    async def start_access_test(user: Identity = Depends(require_admin)) -> leak_check.AccessRun:
        if app.state.answer_queue.closed:
            raise HTTPException(503, STOPPED)
        if not app.state.rules_valid:
            raise HTTPException(409, "Folder rules are invalid. Reload a valid file first.")
        try:
            run = await checks.start_access(user.username)
        except leak_check.LeakCheckConflict as error:
            raise HTTPException(409, str(error)) from None
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        return leak_check.describe_access_run(run)

    @app.get("/api/admin/access-test")
    def latest_access_test(user: Identity = Depends(require_admin)) -> leak_check.LatestAccessRun:
        try:
            row = store.latest_leak_run(("access",))
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None
        return leak_check.LatestAccessRun(leak_check.describe_access_run(row) if row else None)

    @app.post("/api/admin/leak-check/cancel")
    async def cancel_leak_check(user: Identity = Depends(require_admin)) -> leak_check.LeakRun:
        try:
            return leak_check.describe_run(await checks.cancel())
        except leak_check.LeakCheckConflict as error:
            raise HTTPException(409, str(error)) from None
        except store.AuditError:
            raise HTTPException(503, store.AUDIT_FAILURE) from None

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
