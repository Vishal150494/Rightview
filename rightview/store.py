import os
import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from . import access


class StoreError(ValueError):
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


@contextmanager
def _catalog(create=False):
    root = data_dir()
    files = root / "files"
    catalog = root / "catalog.sqlite3"
    if create:
        files.mkdir(parents=True, exist_ok=True)
    else:
        _require(catalog.is_file())
    with closing(sqlite3.connect(catalog)) as db, db:
        db.row_factory = sqlite3.Row
        if create:
            db.execute("""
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
            """)
        yield db, files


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
        return cursor.lastrowid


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
    # The catalog must commit before the previous bytes can be removed.
    (files / row["storage_name"]).unlink(missing_ok=True)


def delete(username, file_id):
    with _catalog() as (db, files):
        row = _file(db, file_id)
        _require(access.may_add(username, row["folder"]))
        db.execute("DELETE FROM files WHERE id = ?", (file_id,))
    (files / row["storage_name"]).unlink(missing_ok=True)


def move(username, file_id, new_folder):
    new_folder = _folder(new_folder)
    with _catalog() as (db, _):
        row = _file(db, file_id)
        _require(access.may_move(username, row["folder"], new_folder))
        _require_available(db, new_folder, row["name"])
        db.execute("UPDATE files SET folder = ? WHERE id = ?", (new_folder, file_id))


# Internal pipeline and search operations. Callers must enforce user access.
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
