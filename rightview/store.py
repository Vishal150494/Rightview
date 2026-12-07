import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from . import access


_FILES_SCHEMA = """
    CREATE TABLE IF NOT EXISTS files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        folder TEXT NOT NULL,
        name TEXT NOT NULL,
        storage_name TEXT UNIQUE NOT NULL,
        fingerprint TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('pending', 'ready', 'unreadable', 'changed', 'missing')
        ),
        chunk_count INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        UNIQUE (folder, name)
    )
"""


_AUDIT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT NOT NULL,
        username TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('add', 'replace', 'delete', 'move', 'question')),
        file_id INTEGER,
        folder TEXT,
        name TEXT,
        fingerprint TEXT,
        new_folder TEXT,
        question TEXT,
        personal INTEGER CHECK (personal IN (0, 1)),
        sent_files TEXT,
        scope_file_count INTEGER,
        excluded_chunk_count INTEGER,
        below_floor_count INTEGER,
        cited_files TEXT,
        outcome TEXT CHECK (
            outcome IN ('answered', 'refused', 'revoked', 'failed', 'stopped', 'searched')
        )
    )
"""


class StoreError(ValueError):
    pass


AUDIT_FAILURE = "Audit log unavailable"


class AuditError(RuntimeError):
    pass


def _require(condition):
    if not condition:
        raise StoreError("File operation refused")


def _folder(folder):
    _require(isinstance(folder, str))
    parts = access._parts(folder.rstrip("/\\"))
    _require(parts)
    return "/".join(parts)


def data_dir():
    return Path(os.environ.get("RIGHTVIEW_DATA_DIR") or "./data")


def _catalog_path():
    root = data_dir()
    catalog = root / "catalog.sqlite3"
    if not catalog.exists() and (stored_names() or (root / "index").exists()):
        raise StoreError("Missing Rightview catalog")
    return catalog


@contextmanager
def _catalog(create=False):
    catalog = _catalog_path()
    files = catalog.parent / "files"
    if create:
        files.mkdir(parents=True, exist_ok=True)
    else:
        _require(catalog.is_file())
    try:
        with closing(sqlite3.connect(catalog)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete = ON")
            if create:
                db.execute(_FILES_SCHEMA)
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='audit'").fetchone() is None:
                # Validate a legacy catalog before making any upgrade persistent.
                _checked_files(db)
                db.execute(_AUDIT_SCHEMA)
            yield db, files
    except sqlite3.IntegrityError:
        raise
    except sqlite3.OperationalError:
        raise StoreError("Catalog could not be opened") from None
    except sqlite3.DatabaseError:
        raise StoreError("Invalid Rightview catalog") from None


def ensure_catalog():
    if not _catalog_path().exists():
        with _catalog(create=True):
            pass


def _file(db, file_id):
    _require(type(file_id) is int and 0 < file_id < 2**63)
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    _require(row is not None)
    return row


def _require_available(db, folder, name):
    existing = db.execute(
        "SELECT 1 FROM files WHERE folder = ? AND name = ?", (folder, name)
    ).fetchone()
    _require(existing is None)


def _write_temp(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return sha256(data).hexdigest()


def _store_bytes(files, data):
    target = files / uuid4().hex
    temporary = target.with_suffix(".tmp")
    fingerprint = _write_temp(temporary, data)
    temporary.rename(target)
    return target.name, fingerprint


def _audit_file(db, username, action, file_id, folder, name, fingerprint, new_folder=None):
    db.execute(
        """INSERT INTO audit
           (occurred_at, username, action, file_id, folder, name, fingerprint, new_folder)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (datetime.now(UTC).isoformat(), username, action, file_id, folder, name, fingerprint, new_folder),
    )


def add(username, folder, name, data):
    folder = _folder(folder)
    _require(isinstance(name, str) and access._parts(name) == (name,)
             and name.lower().endswith(".pdf"))
    _require(isinstance(data, bytes) and access.may_add(username, folder))
    with _catalog(create=True) as (db, files):
        _require_available(db, folder, name)
        storage_name, fingerprint = _store_bytes(files, data)
        cursor = db.execute(
            """INSERT INTO files (folder, name, storage_name, fingerprint, status)
               VALUES (?, ?, ?, ?, 'pending')""",
            (folder, name, storage_name, fingerprint),
        )
        file_id = cursor.lastrowid
        _audit_file(db, username, "add", file_id, folder, name, fingerprint)
        return file_id


def replace(username, file_id, data):
    _require(isinstance(data, bytes))
    with _catalog() as (db, files):
        row = _file(db, file_id)
        _require(access.may_add(username, row["folder"]))
        storage_name, fingerprint = _store_bytes(files, data)
        db.execute(
            """UPDATE files SET storage_name = ?, fingerprint = ?, status = 'pending',
               chunk_count = 0, error = NULL WHERE id = ?""",
            (storage_name, fingerprint, file_id),
        )
        _audit_file(db, username, "replace", file_id, row["folder"], row["name"], fingerprint)
    # The catalog must commit before the previous bytes can be removed.
    (files / row["storage_name"]).unlink(missing_ok=True)


def delete(username, file_id):
    with _catalog() as (db, files):
        row = _file(db, file_id)
        _require(access.may_add(username, row["folder"]))
        db.execute("DELETE FROM files WHERE id = ?", (file_id,))
        _audit_file(db, username, "delete", file_id, row["folder"], row["name"], row["fingerprint"])
    (files / row["storage_name"]).unlink(missing_ok=True)


def move(username, file_id, new_folder):
    new_folder = _folder(new_folder)
    with _catalog() as (db, _):
        row = _file(db, file_id)
        _require(access.may_move(username, row["folder"], new_folder))
        _require_available(db, new_folder, row["name"])
        db.execute("UPDATE files SET folder = ? WHERE id = ?", (new_folder, file_id))
        _audit_file(db, username, "move", file_id, row["folder"], row["name"], row["fingerprint"], new_folder)


# Internal pipeline and search operations. Callers must enforce user access.
@contextmanager
def _audit_catalog():
    try:
        with _catalog() as (db, _):
            yield db
    except (sqlite3.Error, StoreError):
        raise AuditError(AUDIT_FAILURE) from None


def begin_question(username, question, personal, action="question"):
    with _audit_catalog() as db:
        cursor = db.execute(
            """INSERT INTO audit (occurred_at, username, action, question, personal)
               VALUES (?, ?, ?, ?, ?)""",
            (datetime.now(UTC).isoformat(), username, action, question, personal),
        )
        return cursor.lastrowid


def _file_snapshots(files):
    if files is None:
        return None
    snapshots = {file["file_id"]: {key: file[key] for key in ("file_id", "folder", "name")}
                 for file in files}
    return json.dumps(list(snapshots.values()))


def finish_question(row_id, outcome, *, sent_files, scope_file_count, excluded_chunk_count,
                    below_floor_count, cited_files):
    with _audit_catalog() as db:
        result = db.execute(
            """UPDATE audit SET outcome = ?, sent_files = ?, scope_file_count = ?,
               excluded_chunk_count = ?, below_floor_count = ?, cited_files = ?
               WHERE id = ? AND action = 'question' AND outcome IS NULL""",
            (outcome, _file_snapshots(sent_files), scope_file_count, excluded_chunk_count,
             below_floor_count, _file_snapshots(cited_files), row_id),
        )
        if result.rowcount != 1:
            raise AuditError(AUDIT_FAILURE)


def mark_unfinished_questions_stopped():
    with _audit_catalog() as db:
        db.execute("UPDATE audit SET outcome = 'stopped' WHERE action = 'question' AND outcome IS NULL")


def stop_question(row_id):
    with _audit_catalog() as db:
        db.execute("""UPDATE audit SET outcome = 'stopped'
                      WHERE id = ? AND action = 'question' AND outcome IS NULL""", (row_id,))


def ready_chunk_counts():
    with _catalog() as (db, _):
        return db.execute("SELECT id, chunk_count FROM files WHERE status = 'ready'").fetchall()


def file_record(file_id):
    with _catalog() as (db, _):
        return _file(db, file_id)


def read_bytes(file_id):
    with _catalog() as (db, files):
        return (files / _file(db, file_id)["storage_name"]).read_bytes()


def ready_files():
    if not (data_dir() / "catalog.sqlite3").exists():
        return []
    with _catalog() as (db, _):
        return db.execute(
            "SELECT id, folder, name, fingerprint FROM files WHERE status = 'ready'"
        ).fetchall()


def file_statuses():
    if not _catalog_path().exists():
        return []
    with _catalog() as (db, _):
        return db.execute("SELECT id AS file_id, folder, name, status FROM files ORDER BY id").fetchall()


def _finish(file_id, fingerprint, status, chunk_count, error):
    with _catalog() as (db, _):
        result = db.execute(
            """UPDATE files SET status = ?, chunk_count = ?, error = ?
               WHERE id = ? AND fingerprint = ? AND status = 'pending'""",
            (status, chunk_count, error, file_id, fingerprint),
        )
        return result.rowcount == 1


def mark_ready(file_id, fingerprint, chunk_count):
    return _finish(file_id, fingerprint, "ready", chunk_count, None)


def mark_unreadable(file_id, fingerprint, reason):
    return _finish(file_id, fingerprint, "unreadable", 0, reason)


def stored_names():
    files = data_dir() / "files"
    if not files.exists():
        return set()
    return {path.name for path in files.iterdir() if path.is_file()}


def remove_stored(name):
    (data_dir() / "files" / name).unlink()


def all_files():
    if not _catalog_path().exists():
        return []
    with _catalog() as (db, _):
        return _checked_files(db)


def _checked_files(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise StoreError("Invalid Rightview catalog")
    # SQLite omits IF NOT EXISTS when it records the table definition.
    schema = db.execute(
        "SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = 'files'"
    ).fetchone()
    expected = _FILES_SCHEMA.replace("IF NOT EXISTS ", "")
    if schema is None or schema[0].split() != expected.split():
        raise StoreError("Invalid Rightview catalog")
    rows = db.execute("SELECT * FROM files ORDER BY id").fetchall()
    if any(not re.fullmatch("[0-9a-f]{32}", row["storage_name"]) for row in rows):
        raise StoreError("Invalid Rightview catalog")
    return rows


def _set_status(file_id, status):
    with _catalog() as (db, _):
        db.execute(
            "UPDATE files SET status = ?, chunk_count = 0, error = NULL WHERE id = ?",
            (status, file_id),
        )


def mark_missing(file_id):
    _set_status(file_id, "missing")


def mark_changed(file_id):
    _set_status(file_id, "changed")


def reset_pending(file_id):
    _set_status(file_id, "pending")
