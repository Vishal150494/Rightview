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
from .lock import locked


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


_AUDIT_SCHEMA_V1 = """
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

_AUDIT_SCHEMA_V2 = (_AUDIT_SCHEMA_V1
    .replace("'delete', 'move', 'question'", "'delete', 'move', 'question', 'remove', "
             "'override_set', 'override_remove', 'rules_reload', 'audit_clear'")
    .replace("        question TEXT,", "        details TEXT,\n        question TEXT,"))

_AUDIT_SCHEMA = _AUDIT_SCHEMA_V2.replace("'audit_clear'", "'audit_clear', 'leak_check'")

_OVERRIDES_SCHEMA = """
    CREATE TABLE IF NOT EXISTS overrides (
        file_id INTEGER PRIMARY KEY,
        grants TEXT NOT NULL
    )
"""

_LEAK_RUNS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS leak_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('quick', 'full')),
        status TEXT NOT NULL CHECK (status IN ('running', 'done', 'stopped', 'failed')),
        started_at TEXT NOT NULL,
        finished_at TEXT,
        started_by TEXT NOT NULL,
        model TEXT,
        excerpts INTEGER NOT NULL,
        results TEXT NOT NULL
    )
"""

AUDIT_ACTIONS = ("add", "replace", "delete", "move", "question", "remove",
                 "override_set", "override_remove", "rules_reload", "audit_clear", "leak_check")


class StoreError(ValueError):
    pass


class FileMissing(StoreError):
    pass


class FileNameExists(StoreError):
    pass


class OverrideMissing(StoreError):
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


def _schema_matches(db, name, expected):
    row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None and row[0].split() == expected.replace("IF NOT EXISTS ", "").split()


def _replace_audit(db, old_schema, extra_columns=""):
    if not _schema_matches(db, "audit", old_schema):
        raise StoreError("Invalid Rightview catalog")
    old_sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name='audit'").fetchone()
    db.execute("ALTER TABLE audit RENAME TO audit_old")
    db.execute(_AUDIT_SCHEMA)
    columns = ("id, occurred_at, username, action, file_id, folder, name, fingerprint, "
               "new_folder, question, personal, sent_files, scope_file_count, "
               "excluded_chunk_count, below_floor_count, cited_files, outcome" + extra_columns)
    db.execute(f"INSERT INTO audit ({columns}) SELECT {columns} FROM audit_old")
    db.execute("DROP TABLE audit_old")
    if old_sequence:
        db.execute("DELETE FROM sqlite_sequence WHERE name='audit'")
        db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('audit', ?)", (old_sequence[0],))


def _upgrade_catalog(db, version):
    _checked_files(db)
    if version == 0:
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='audit'").fetchone():
            _replace_audit(db, _AUDIT_SCHEMA_V1)
        else:
            db.execute(_AUDIT_SCHEMA)
        db.execute(_OVERRIDES_SCHEMA)
    else:
        if not _schema_matches(db, "overrides", _OVERRIDES_SCHEMA):
            raise StoreError("Invalid Rightview catalog")
        _replace_audit(db, _AUDIT_SCHEMA_V2, ", details")
    db.execute(_LEAK_RUNS_SCHEMA)
    if not _schema_matches(db, "leak_runs", _LEAK_RUNS_SCHEMA):
        raise StoreError("Invalid Rightview catalog")
    db.execute("PRAGMA user_version = 3")


def _create_catalog(db):
    db.execute("BEGIN IMMEDIATE")
    db.execute(_FILES_SCHEMA)
    db.execute(_AUDIT_SCHEMA)
    db.execute(_OVERRIDES_SCHEMA)
    db.execute(_LEAK_RUNS_SCHEMA)
    db.execute("PRAGMA user_version = 3")
    db.commit()


@contextmanager
def _catalog(create=False, upgrade=False):
    catalog = _catalog_path()
    new = not catalog.exists()
    files = catalog.parent / "files"
    if create:
        files.mkdir(parents=True, exist_ok=True)
    else:
        _require(catalog.is_file())
    try:
        with closing(sqlite3.connect(catalog)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete = ON")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if create and new:
                _create_catalog(db)
            elif upgrade and version in (0, 2):
                if version == 0 and db.execute("SELECT 1 FROM sqlite_schema").fetchone() is None:
                    _create_catalog(db)
                else:
                    db.execute("BEGIN IMMEDIATE")
                    _upgrade_catalog(db, version)
            elif (version != 3 or not _schema_matches(db, "audit", _AUDIT_SCHEMA)
                  or not _schema_matches(db, "overrides", _OVERRIDES_SCHEMA)
                  or not _schema_matches(db, "leak_runs", _LEAK_RUNS_SCHEMA)):
                raise StoreError("Invalid Rightview catalog")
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
    else:
        with _catalog(upgrade=True):
            pass


def _file(db, file_id):
    if type(file_id) is not int or not 0 < file_id < 2**63:
        raise FileMissing("File operation refused")
    row = db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise FileMissing("File operation refused")
    return row


def _require_available(db, folder, name):
    existing = db.execute(
        "SELECT 1 FROM files WHERE folder = ? AND name = ?", (folder, name)
    ).fetchone()
    if existing is not None:
        raise FileNameExists("File operation refused")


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


def _audit_file(db, username, action, file_id, folder, name, fingerprint, new_folder=None,
                details=None):
    db.execute(
        """INSERT INTO audit
           (occurred_at, username, action, file_id, folder, name, fingerprint, new_folder, details)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (datetime.now(UTC).isoformat(), username, action, file_id, folder, name, fingerprint,
         new_folder, json.dumps(details) if details is not None else None),
    )


def _require_pdf_name(name):
    _require(isinstance(name, str) and access._parts(name) == (name,)
             and name.lower().endswith(".pdf"))


def add(username, folder, name, data):
    folder = _folder(folder)
    _require_pdf_name(name)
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


def replace(username, file_id, data, *, name=None):
    _require(isinstance(data, bytes))
    with _catalog() as (db, files):
        row = _file(db, file_id)
        folder, previous_name = row["folder"], row["name"]
        _require(access.may_add(username, folder))
        if name is None:
            name = previous_name
        details = None
        if name != previous_name:
            _require_pdf_name(name)
            _require_available(db, folder, name)
            details = {"previous_name": previous_name}
        storage_name, fingerprint = _store_bytes(files, data)
        db.execute(
            """UPDATE files SET name = ?, storage_name = ?, fingerprint = ?, status = 'pending',
               chunk_count = 0, error = NULL WHERE id = ?""",
            (name, storage_name, fingerprint, file_id),
        )
        _audit_file(db, username, "replace", file_id, folder, name, fingerprint, details=details)
    # The catalog must commit before the previous bytes can be removed.
    (files / row["storage_name"]).unlink(missing_ok=True)


def _delete(username, file_id, action):
    if action == "remove":
        _require(access.is_admin(username))
    with _catalog() as (db, files):
        row = _file(db, file_id)
        if action == "delete":
            _require(access.may_add(username, row["folder"]))
        override = db.execute("SELECT grants FROM overrides WHERE file_id=?", (file_id,)).fetchone()
        db.execute("DELETE FROM files WHERE id = ?", (file_id,))
        db.execute("DELETE FROM overrides WHERE file_id = ?", (file_id,))
        details = {"override": json.loads(override[0])} if override else None
        _audit_file(db, username, action, file_id, row["folder"], row["name"], row["fingerprint"],
                    details=details)
    (files / row["storage_name"]).unlink(missing_ok=True)


def delete(username, file_id):
    _delete(username, file_id, "delete")


def remove(username, file_id):
    _delete(username, file_id, "remove")


@locked
def set_override(username, file_id, grants):
    _require(access.is_admin(username))
    with _catalog() as (db, _):
        row = _file(db, file_id)
        access.validate_override(grants, f"{row['folder']}/{row['name']}")
        previous = db.execute("SELECT grants FROM overrides WHERE file_id=?", (file_id,)).fetchone()
        before = json.loads(previous[0]) if previous else None
        db.execute("INSERT OR REPLACE INTO overrides (file_id, grants) VALUES (?, ?)",
                   (file_id, json.dumps(grants)))
        _audit_file(db, username, "override_set", file_id, row["folder"], row["name"],
                    row["fingerprint"], details={"before": before, "after": grants})


@locked
def remove_override(username, file_id):
    _require(access.is_admin(username))
    with _catalog() as (db, _):
        row = _file(db, file_id)
        previous = db.execute("SELECT grants FROM overrides WHERE file_id=?", (file_id,)).fetchone()
        if previous is None:
            raise OverrideMissing("File operation refused")
        db.execute("DELETE FROM overrides WHERE file_id=?", (file_id,))
        _audit_file(db, username, "override_remove", file_id, row["folder"], row["name"],
                    row["fingerprint"], details={"before": json.loads(previous[0])})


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
    except (sqlite3.Error, StoreError, ValueError):
        raise AuditError(AUDIT_FAILURE) from None


def begin_question(username, question, personal, action="question"):
    with _audit_catalog() as db:
        cursor = db.execute(
            """INSERT INTO audit (occurred_at, username, action, question, personal)
               VALUES (?, ?, ?, ?, ?)""",
            (datetime.now(UTC).isoformat(), username, action, question, personal),
        )
        return cursor.lastrowid


def begin_leak_question(run, username, question, personal):
    details = {"run_id": run["id"], "by": run["started_by"], "kind": run["kind"]}
    with _audit_catalog() as db:
        row = db.execute(
            """INSERT INTO audit (occurred_at, username, action, question, personal, details)
               SELECT ?, ?, 'leak_check', ?, ?, ? FROM leak_runs WHERE id = ? AND status = 'running'
               RETURNING id""",
            (datetime.now(UTC).isoformat(), username, question, personal, json.dumps(details), run["id"]),
        ).fetchone()
        return row["id"] if row else None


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
               WHERE id = ? AND action IN ('question', 'leak_check') AND outcome IS NULL""",
            (outcome, _file_snapshots(sent_files), scope_file_count, excluded_chunk_count,
             below_floor_count, _file_snapshots(cited_files), row_id),
        )
        if result.rowcount != 1:
            raise AuditError(AUDIT_FAILURE)


def mark_unfinished_questions_stopped():
    with _audit_catalog() as db:
        db.execute("""UPDATE audit SET outcome = 'stopped'
                      WHERE action IN ('question', 'leak_check') AND outcome IS NULL""")


def stop_question(row_id):
    with _audit_catalog() as db:
        db.execute("""UPDATE audit SET outcome = 'stopped'
                      WHERE id = ? AND action = 'question' AND outcome IS NULL""", (row_id,))


def latest_leak_run():
    with _audit_catalog() as db:
        row = db.execute("SELECT * FROM leak_runs ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def begin_leak_run(kind, started_by, model, excerpts):
    with _audit_catalog() as db:
        row = db.execute(
            """INSERT INTO leak_runs (kind, status, started_at, started_by, model, excerpts, results)
               SELECT ?, 'running', ?, ?, ?, ?, '[]'
               WHERE NOT EXISTS (SELECT 1 FROM leak_runs WHERE status = 'running')
               RETURNING *""",
            (kind, datetime.now(UTC).isoformat(), started_by, model, excerpts),
        ).fetchone()
        return dict(row) if row else None


def append_leak_result(run_id, result):
    with _audit_catalog() as db:
        return db.execute(
            """UPDATE leak_runs SET results = json_insert(results, '$[#]', json(?))
               WHERE id = ? AND status = 'running'""",
            (json.dumps(result), run_id),
        ).rowcount == 1


def finish_leak_run(run_id, status):
    with _audit_catalog() as db:
        db.execute("""UPDATE leak_runs SET status = ?, finished_at = ?
                      WHERE id = ? AND status = 'running'""",
                   (status, datetime.now(UTC).isoformat(), run_id))
        return dict(db.execute("SELECT * FROM leak_runs WHERE id = ?", (run_id,)).fetchone())


def cancel_leak_run():
    with _audit_catalog() as db:
        row = db.execute(
            """UPDATE leak_runs SET status = 'stopped', finished_at = ?
               WHERE kind = 'full' AND status = 'running' RETURNING *""",
            (datetime.now(UTC).isoformat(),),
        ).fetchone()
        return dict(row) if row else None


def mark_unfinished_leak_runs_stopped():
    with _audit_catalog() as db:
        db.execute("""UPDATE leak_runs SET status = 'stopped', finished_at = ?
                      WHERE status = 'running'""", (datetime.now(UTC).isoformat(),))


def record_rules_reload(username, ok, folders, files):
    details = {"ok": True, "folders": folders, "files": files} if ok else {"ok": False}
    with _audit_catalog() as db:
        db.execute("""INSERT INTO audit (occurred_at, username, action, details)
                      VALUES (?, ?, 'rules_reload', ?)""",
                   (datetime.now(UTC).isoformat(), username, json.dumps(details)))


def read_audit(before=None, limit=100, action=None, username=None):
    where, values = [], []
    for clause, value in (("id < ?", before), ("action = ?", action), ("username = ?", username)):
        if value is not None:
            where.append(clause)
            values.append(value)
    predicate = " WHERE " + " AND ".join(where) if where else ""
    with _audit_catalog() as db:
        rows = db.execute(
            """SELECT id, occurred_at, username, action, file_id, folder, name, new_folder,
                      question, personal, sent_files, cited_files, scope_file_count,
                      excluded_chunk_count, below_floor_count, outcome, details
               FROM audit""" + predicate + " ORDER BY id DESC LIMIT ?", (*values, limit + 1)
        ).fetchall()
        entries = []
        for row in rows[:limit]:
            entry = dict(row)
            if entry["personal"] is not None:
                entry["personal"] = bool(entry["personal"])
            for field in ("sent_files", "cited_files", "details"):
                if entry[field] is not None:
                    entry[field] = json.loads(entry[field])
            if entry["details"] is not None and not isinstance(entry["details"], dict):
                raise AuditError(AUDIT_FAILURE)
            entries.append(entry)
        return entries, entries[-1]["id"] if len(rows) > limit else None


def clear_audit(username, up_to_id):
    with _audit_catalog() as db:
        deleted = db.execute(
            """DELETE FROM audit WHERE id <= ?
               AND NOT (action IN ('question', 'leak_check') AND outcome IS NULL)""", (up_to_id,)
        ).rowcount
        db.execute("""INSERT INTO audit (occurred_at, username, action, details)
                      VALUES (?, ?, 'audit_clear', ?)""",
                   (datetime.now(UTC).isoformat(), username,
                    json.dumps({"up_to_id": up_to_id, "deleted": deleted})))
        return deleted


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
        rows = db.execute(
            """SELECT files.id, folder, name, fingerprint, overrides.grants AS override
               FROM files LEFT JOIN overrides ON overrides.file_id = files.id
               WHERE status = 'ready'"""
        ).fetchall()
        return [dict(row) | {"override": json.loads(row["override"]) if row["override"] is not None else None}
                for row in rows]


def file_statuses():
    if not _catalog_path().exists():
        return []
    with _catalog() as (db, _):
        return db.execute("SELECT id AS file_id, folder, name, status FROM files ORDER BY id").fetchall()


def access_files():
    with _catalog() as (db, _):
        rows = db.execute(
            """SELECT files.id AS file_id, folder, name, status, error, overrides.grants AS override
               FROM files LEFT JOIN overrides ON overrides.file_id = files.id ORDER BY files.id"""
        ).fetchall()
        return [dict(row) | {"override": json.loads(row["override"]) if row["override"] is not None else None}
                for row in rows]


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
