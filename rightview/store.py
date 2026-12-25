import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from . import access
from .lock import locked


_FILES_SCHEMA_V3 = """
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

_FILES_SCHEMA = _FILES_SCHEMA_V3.replace(
    "        UNIQUE (folder, name)",
    "        size_bytes INTEGER,\n        added_at TEXT,\n        added_by TEXT,\n        UNIQUE (folder, name)",
)

_FOLDERS_SCHEMA_V4 = """
    CREATE TABLE IF NOT EXISTS folders (
        path TEXT PRIMARY KEY,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
"""

# Top-level folders created in the app carry their own read and add lists (D82); subfolders keep NULLs.
_FOLDERS_SCHEMA = _FOLDERS_SCHEMA_V4.replace(
    "        created_at TEXT NOT NULL",
    "        created_at TEXT NOT NULL,\n        readers TEXT,\n        everyone INTEGER CHECK (everyone IN (0, 1)),"
    "\n        adders TEXT",
)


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

_AUDIT_SCHEMA_V3 = _AUDIT_SCHEMA_V2.replace("'audit_clear'", "'audit_clear', 'leak_check'")
_AUDIT_SCHEMA_V4 = _AUDIT_SCHEMA_V3.replace("'leak_check'", "'leak_check', 'folder'")
_AUDIT_SCHEMA = _AUDIT_SCHEMA_V4.replace(
    "'folder'", "'folder', 'export', 'user_add', 'user_remove', 'password_reset', 'password_change'")

_HISTORY_SCHEMA = """
    CREATE TABLE history (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL,
        asked_at TEXT NOT NULL,
        question TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('running', 'answered', 'refused', 'stopped', 'failed')),
        answer TEXT,
        sent_files TEXT NOT NULL DEFAULT '[]',
        sources TEXT NOT NULL DEFAULT '[]'
    )
"""

_OVERRIDES_SCHEMA = """
    CREATE TABLE IF NOT EXISTS overrides (
        file_id INTEGER PRIMARY KEY,
        grants TEXT NOT NULL
    )
"""

_LEAK_RUNS_SCHEMA_V3 = """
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

# The access self-test (D86) shares the run table so only one check runs at a time.
_LEAK_RUNS_SCHEMA = _LEAK_RUNS_SCHEMA_V3.replace("'quick', 'full'", "'quick', 'full', 'access'")

AUDIT_ACTIONS = ("add", "replace", "delete", "move", "question", "remove",
                 "override_set", "override_remove", "rules_reload", "audit_clear", "leak_check", "folder",
                 "export", "user_add", "user_remove", "password_reset", "password_change")


class StoreError(ValueError):
    pass


class FileMissing(StoreError):
    pass


class FileNameExists(StoreError):
    pass


class FolderExists(StoreError):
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
    _restore_sequence(db, "audit", old_sequence)


def _restore_sequence(db, table, old_sequence):
    if old_sequence:
        db.execute("DELETE FROM sqlite_sequence WHERE name=?", (table,))
        db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, old_sequence[0]))


def _replace_files(db, files, old_rows):
    old_sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name='files'").fetchone()
    db.execute("ALTER TABLE files RENAME TO files_old")
    db.execute(_FILES_SCHEMA)
    db.execute("""
        WITH history AS (
            SELECT file_id, occurred_at, username,
                   ROW_NUMBER() OVER (PARTITION BY file_id ORDER BY occurred_at DESC, id DESC) AS newest
            FROM audit WHERE action IN ('add', 'replace')
        )
        INSERT INTO files (id, folder, name, storage_name, fingerprint, status, chunk_count, error,
                           added_at, added_by)
        SELECT f.id, f.folder, f.name, f.storage_name, f.fingerprint, f.status, f.chunk_count, f.error,
               h.occurred_at, h.username
        FROM files_old f LEFT JOIN history h ON h.file_id = f.id AND h.newest = 1
    """)
    for row in old_rows:
        try:
            size = (files / row["storage_name"]).stat().st_size
        except FileNotFoundError:
            continue
        db.execute("UPDATE files SET size_bytes = ? WHERE id = ?", (size, row["id"]))
    db.execute("DROP TABLE files_old")
    _restore_sequence(db, "files", old_sequence)


def _replace_folders(db):
    if not _schema_matches(db, "folders", _FOLDERS_SCHEMA_V4):
        raise StoreError("Invalid Rightview catalog")
    db.execute("ALTER TABLE folders RENAME TO folders_old")
    db.execute(_FOLDERS_SCHEMA)
    db.execute("""INSERT INTO folders (path, created_by, created_at)
                  SELECT path, created_by, created_at FROM folders_old""")
    db.execute("DROP TABLE folders_old")


def _replace_leak_runs(db):
    if not _schema_matches(db, "leak_runs", _LEAK_RUNS_SCHEMA_V3):
        raise StoreError("Invalid Rightview catalog")
    old_sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name='leak_runs'").fetchone()
    db.execute("ALTER TABLE leak_runs RENAME TO leak_runs_old")
    db.execute(_LEAK_RUNS_SCHEMA)
    db.execute("INSERT INTO leak_runs SELECT * FROM leak_runs_old")
    db.execute("DROP TABLE leak_runs_old")
    _restore_sequence(db, "leak_runs", old_sequence)


def _upgrade_catalog(db, files, version):
    if version == 4:
        # v4 -> v5 widens the audit actions and leak run kinds, and adds folder read and add lists.
        _checked_files(db)
        if not _schema_matches(db, "overrides", _OVERRIDES_SCHEMA):
            raise StoreError("Invalid Rightview catalog")
        _replace_leak_runs(db)
        _replace_folders(db)
        _replace_audit(db, _AUDIT_SCHEMA_V4, ", details")
        return
    if not _schema_matches(db, "files", _FILES_SCHEMA_V3):
        raise StoreError("Invalid Rightview catalog")
    old_rows = _validated_file_rows(db)
    if version == 0:
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='audit'").fetchone():
            _replace_audit(db, _AUDIT_SCHEMA_V1)
        else:
            db.execute(_AUDIT_SCHEMA)
        db.execute(_OVERRIDES_SCHEMA)
    else:
        if not _schema_matches(db, "overrides", _OVERRIDES_SCHEMA):
            raise StoreError("Invalid Rightview catalog")
        _replace_audit(db, _AUDIT_SCHEMA_V3 if version == 3 else _AUDIT_SCHEMA_V2, ", details")
    if version < 3:
        db.execute(_LEAK_RUNS_SCHEMA)
    else:
        _replace_leak_runs(db)
    db.execute(_FOLDERS_SCHEMA)
    if (not _schema_matches(db, "leak_runs", _LEAK_RUNS_SCHEMA)
            or not _schema_matches(db, "folders", _FOLDERS_SCHEMA)):
        raise StoreError("Invalid Rightview catalog")
    _replace_files(db, files, old_rows)


def _create_history(db):
    db.execute(_HISTORY_SCHEMA)
    db.execute("CREATE INDEX history_by_username ON history (username, id)")
    db.execute("PRAGMA user_version = 6")


def _create_catalog(db):
    db.execute("BEGIN IMMEDIATE")
    db.execute(_FILES_SCHEMA)
    db.execute(_FOLDERS_SCHEMA)
    db.execute(_AUDIT_SCHEMA)
    db.execute(_OVERRIDES_SCHEMA)
    db.execute(_LEAK_RUNS_SCHEMA)
    _create_history(db)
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
            elif upgrade and version in (0, 2, 3, 4, 5):
                if version == 0 and db.execute("SELECT 1 FROM sqlite_schema").fetchone() is None:
                    if len(stored_names()) > 1:
                        raise StoreError("Invalid Rightview catalog")
                    _create_catalog(db)
                else:
                    db.execute("BEGIN IMMEDIATE")
                    if version < 5:
                        _upgrade_catalog(db, files, version)
                    _create_history(db)
            if (db.execute("PRAGMA user_version").fetchone()[0] != 6
                  or not _schema_matches(db, "history", _HISTORY_SCHEMA)
                  or not _schema_matches(db, "audit", _AUDIT_SCHEMA)
                  or not _schema_matches(db, "files", _FILES_SCHEMA)
                  or not _schema_matches(db, "folders", _FOLDERS_SCHEMA)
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


def _require_changeable(db, username, row):
    # Add rights alone are not enough to replace, delete or move a file: the caller must also
    # be able to read it (folder rule or override), or an add-only account could move a file
    # into a folder it reads (D20 fix-up).
    override = db.execute("SELECT grants FROM overrides WHERE file_id=?", (row["id"],)).fetchone()
    _require(access.may_change(username, f"{row['folder']}/{row['name']}",
                               json.loads(override[0]) if override else None))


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
                details=None, *, occurred_at=None):
    db.execute(
        """INSERT INTO audit
           (occurred_at, username, action, file_id, folder, name, fingerprint, new_folder, details)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (occurred_at or datetime.now(UTC).isoformat(), username, action, file_id, folder, name, fingerprint,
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
        now = datetime.now(UTC).isoformat()
        cursor = db.execute(
            """INSERT INTO files (folder, name, storage_name, fingerprint, status, size_bytes, added_at, added_by)
               VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)""",
            (folder, name, storage_name, fingerprint, len(data), now, username),
        )
        file_id = cursor.lastrowid
        _audit_file(db, username, "add", file_id, folder, name, fingerprint, occurred_at=now)
        return file_id


def replace(username, file_id, data, *, name=None):
    _require(isinstance(data, bytes))
    with _catalog() as (db, files):
        row = _file(db, file_id)
        folder, previous_name = row["folder"], row["name"]
        _require_changeable(db, username, row)
        if name is None:
            name = previous_name
        details = None
        if name != previous_name:
            _require_pdf_name(name)
            _require_available(db, folder, name)
            details = {"previous_name": previous_name}
        storage_name, fingerprint = _store_bytes(files, data)
        now = datetime.now(UTC).isoformat()
        db.execute(
            """UPDATE files SET name = ?, storage_name = ?, fingerprint = ?, status = 'pending',
               chunk_count = 0, error = NULL, size_bytes = ?, added_at = ?, added_by = ? WHERE id = ?""",
            (name, storage_name, fingerprint, len(data), now, username, file_id),
        )
        _audit_file(db, username, "replace", file_id, folder, name, fingerprint,
                    details=details, occurred_at=now)
    # The catalog must commit before the previous bytes can be removed.
    (files / row["storage_name"]).unlink(missing_ok=True)


def _delete(username, file_id, action):
    if action == "remove":
        _require(access.is_admin(username))
    with _catalog() as (db, files):
        row = _file(db, file_id)
        if action == "delete":
            _require_changeable(db, username, row)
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
        _require_changeable(db, username, row)
        _require_available(db, new_folder, row["name"])
        db.execute("UPDATE files SET folder = ? WHERE id = ?", (new_folder, file_id))
        _audit_file(db, username, "move", file_id, row["folder"], row["name"], row["fingerprint"], new_folder)


def create_folder(username, folder):
    folder = _folder(folder)
    _require(access.may_add(username, folder))
    with _catalog() as (db, _):
        db.execute("BEGIN IMMEDIATE")
        if (folder in access.rule_folders()
                or db.execute("SELECT 1 FROM files WHERE folder = ? LIMIT 1", (folder,)).fetchone()
                or db.execute("SELECT 1 FROM folders WHERE path = ?", (folder,)).fetchone()):
            raise FolderExists("File operation refused")
        now = datetime.now(UTC).isoformat()
        db.execute("INSERT INTO folders (path, created_by, created_at) VALUES (?, ?, ?)",
                   (folder, username, now))
        _audit_file(db, username, "folder", None, folder, None, None, occurred_at=now)
        return now


def delete_folder(username, folder):
    """Delete an empty folder that was created in the app: a main folder by its creator or an admin,
    a subfolder by anyone who may add to it."""
    with _catalog() as (db, _):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM folders WHERE path = ?", (folder,)).fetchone()
        if row is None:
            raise FileMissing("File operation refused")
        if row["readers"] is not None:
            _require(username == row["created_by"] or access.is_admin(username))
        else:
            _require(access.may_add(username, folder))
        below = folder + "/"
        inside = [path for table, column in (("files", "folder"), ("folders", "path"))
                  for (path,) in db.execute(f"SELECT DISTINCT {column} FROM {table}")
                  if path.startswith(below) or (table == "files" and path == folder)]
        if inside or any(path.startswith(below) for path in access.rule_folders()):
            raise FolderExists("File operation refused")
        db.execute("DELETE FROM folders WHERE path = ?", (folder,))
        _audit_file(db, username, "folder", None, folder, None, None, details={"deleted": True})


def _top_level_taken(db, folder):
    key = access.lookalike_key(folder)
    names = {path.split("/")[0] for path in access.rule_folders()}
    for table, column in (("files", "folder"), ("folders", "path")):
        names.update(row[0].split("/")[0] for row in db.execute(f"SELECT DISTINCT {column} FROM {table}"))
    return any(access.lookalike_key(name) == key for name in names)


def create_top_folder(username, folder, readers, everyone, adders):
    """Create a top-level folder with its own read and add lists. The caller validates the names."""
    folder = _folder(folder)
    _require("/" not in folder and access.has_add_grant(username))
    # Every adder also reads (D82 fix-up).
    adders = sorted(set(adders) | {username})
    readers = sorted(set(readers) | set(adders))
    with _catalog() as (db, _):
        db.execute("BEGIN IMMEDIATE")
        if _top_level_taken(db, folder):
            raise FolderExists("File operation refused")
        now = datetime.now(UTC).isoformat()
        db.execute("""INSERT INTO folders (path, created_by, created_at, readers, everyone, adders)
                      VALUES (?, ?, ?, ?, ?, ?)""",
                   (folder, username, now, json.dumps(readers), int(everyone), json.dumps(adders)))
        _audit_file(db, username, "folder", None, folder, None, None, occurred_at=now,
                    details={"readers": readers, "everyone": bool(everyone), "adders": adders})
        return now


def update_top_folder(username, folder, readers, everyone, adders):
    """Change the read and add lists of an app-created top-level folder (creator or admin)."""
    with _catalog() as (db, _):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM folders WHERE path = ? AND readers IS NOT NULL", (folder,)).fetchone()
        if row is None:
            raise FileMissing("File operation refused")
        _require(username == row["created_by"] or access.is_admin(username))
        creator = row["created_by"]
        always = set() if creator.endswith(REMOVED_CREATOR) else {creator}
        adders = sorted(set(adders) | always)
        readers = sorted(set(readers) | set(adders))
        before = {"readers": json.loads(row["readers"]), "everyone": bool(row["everyone"]),
                  "adders": json.loads(row["adders"])}
        db.execute("UPDATE folders SET readers = ?, everyone = ?, adders = ? WHERE path = ?",
                   (json.dumps(readers), int(everyone), json.dumps(adders), folder))
        _audit_file(db, username, "folder", None, folder, None, None,
                    details={"readers": readers, "everyone": bool(everyone), "adders": adders,
                             "before": before})


# A removed creator keeps their name for history, with a suffix no username can have,
# so a later account with the same name never gets creator rights back.
REMOVED_CREATOR = " (removed)"


def remove_account(admin, username, delete_account=None):
    """Take a removed account out of every app folder's lists and audit it, in one catalog transaction.

    delete_account() runs inside the transaction, so a refusal there (last admin) changes nothing here.
    Without it, recover an interrupted removal and audit only if there were leftover grants.
    """
    with _catalog() as (db, _):
        db.execute("BEGIN IMMEDIATE")
        changed = []
        for row in db.execute("SELECT * FROM folders WHERE readers IS NOT NULL ORDER BY path").fetchall():
            readers, adders = json.loads(row["readers"]), json.loads(row["adders"])
            creator = row["created_by"] == username
            if username not in readers and username not in adders and not creator:
                continue
            db.execute("UPDATE folders SET readers = ?, adders = ?, created_by = ? WHERE path = ?",
                       (json.dumps([name for name in readers if name != username]),
                        json.dumps([name for name in adders if name != username]),
                        username + REMOVED_CREATOR if creator else row["created_by"], row["path"]))
            changed.append({"folder": row["path"], "reader": username in readers,
                            "adder": username in adders, "creator": creator})
        # A per-file override naming the account loses that grant, so a later account with the same
        # name inherits nothing. An override left empty stays as an empty list: nobody reads the file
        # (D83), it never falls back to the folder rule.
        grant = f"user:{username}"
        files = []
        for row in db.execute("""SELECT files.id, folder, name, grants FROM overrides
                                 JOIN files ON files.id = overrides.file_id ORDER BY files.id""").fetchall():
            grants = json.loads(row["grants"])
            if grant not in grants:
                continue
            db.execute("UPDATE overrides SET grants = ? WHERE file_id = ?",
                       (json.dumps([item for item in grants if item != grant]), row["id"]))
            files.append({"file_id": row["id"], "folder": row["folder"], "name": row["name"], "removed": grant})
        if delete_account is not None or changed or files:
            details = ({"username": username} | ({"folders": changed} if changed else {})
                       | ({"files": files} if files else {}))
            db.execute("INSERT INTO audit (occurred_at, username, action, details) VALUES (?, ?, 'user_remove', ?)",
                       (datetime.now(UTC).isoformat(), admin, json.dumps(details)))
        if delete_account is not None:
            delete_account()
        db.execute("DELETE FROM history WHERE username = ?", (username,))
        return bool(changed or files)


def top_folder_rules():
    with _catalog() as (db, _):
        return [{"path": row["path"], "created_by": row["created_by"], "readers": json.loads(row["readers"]),
                 "everyone": bool(row["everyone"]), "adders": json.loads(row["adders"])}
                for row in db.execute("SELECT * FROM folders WHERE readers IS NOT NULL ORDER BY path")]


def created_folders():
    with _catalog() as (db, _):
        return dict(db.execute("SELECT path, created_at FROM folders"))


def record_user_action(username, action, target):
    """Audit an account change. Details hold the account name only, never a password."""
    _require(action in ("user_add", "user_remove", "password_reset", "password_change"))
    with _audit_catalog() as db:
        db.execute("""INSERT INTO audit (occurred_at, username, action, details) VALUES (?, ?, ?, ?)""",
                   (datetime.now(UTC).isoformat(), username, action, json.dumps({"username": target})))


# Internal pipeline and search operations. Callers must enforce user access.
@contextmanager
def _audit_catalog():
    try:
        with _catalog() as (db, _):
            yield db
    except (sqlite3.Error, StoreError, ValueError):
        raise AuditError(AUDIT_FAILURE) from None


def begin_question(username, question, personal, action="question", *, save_history=False):
    with _audit_catalog() as db:
        asked_at = datetime.now(UTC).isoformat()
        cursor = db.execute(
            """INSERT INTO audit (occurred_at, username, action, question, personal)
               VALUES (?, ?, ?, ?, ?)""",
            (asked_at, username, action, question, personal),
        )
        if save_history:
            db.execute("""INSERT INTO history (id, username, asked_at, question, status)
                          VALUES (?, ?, ?, ?, 'running')""",
                       (cursor.lastrowid, username, asked_at, question))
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
                    below_floor_count, cited_files, history_answer=None, history_files=()):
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
        if history_answer is not None or outcome == "failed":
            status = "refused" if outcome == "revoked" else outcome
            sources = [{key: source[key] for key in ("file_id", "page")} for source in cited_files] \
                if status == "answered" else []
            db.execute("""UPDATE history SET status = ?, answer = ?, sent_files = ?, sources = ?
                          WHERE id = ? AND status = 'running'""",
                       (status, history_answer, json.dumps(history_files), json.dumps(sources), row_id))


def mark_unfinished_questions_stopped():
    with _audit_catalog() as db:
        db.execute("""UPDATE audit SET outcome = 'stopped'
                      WHERE action IN ('question', 'leak_check') AND outcome IS NULL""")
        db.execute("UPDATE history SET status = 'stopped' WHERE status = 'running'")


def stop_question(row_id):
    with _audit_catalog() as db:
        db.execute("""UPDATE audit SET outcome = 'stopped'
                      WHERE id = ? AND action = 'question' AND outcome IS NULL""", (row_id,))
        db.execute("UPDATE history SET status = 'stopped' WHERE id = ? AND status = 'running'", (row_id,))


def read_history(username, before, limit=50):
    cursor = " AND id < ?" if before is not None else ""
    params = (username, before) if before is not None else (username,)
    with _catalog() as (db, _):
        rows = db.execute(
            f"SELECT * FROM history WHERE username = ?{cursor} ORDER BY id DESC LIMIT ?", (*params, limit + 1)
        ).fetchall()
        return rows[:limit], len(rows) > limit


def delete_history(username, entry_id=None):
    with _catalog() as (db, _):
        if entry_id is None:
            return db.execute("DELETE FROM history WHERE username = ?", (username,)).rowcount
        return db.execute("DELETE FROM history WHERE username = ? AND id = ?", (username, entry_id)).rowcount


def delete_orphan_history(usernames):
    _require(usernames)
    with _catalog() as (db, _):
        db.execute("DELETE FROM history WHERE username NOT IN (SELECT value FROM json_each(?))",
                   (json.dumps(list(usernames)),))


def latest_leak_run(kinds=("quick", "full")):
    with _audit_catalog() as db:
        row = db.execute(f"""SELECT * FROM leak_runs WHERE kind IN ({', '.join('?' * len(kinds))})
                             ORDER BY id DESC LIMIT 1""", kinds).fetchone()
        return dict(row) if row else None


def begin_access_test(admin):
    """Start the access self-test and its audit row in one transaction (D86)."""
    with _audit_catalog() as db:
        run = _begin_leak_run(db, "access", admin, None, 0)
        if run is None:
            return None
        row_id = db.execute(
            """INSERT INTO audit (occurred_at, username, action, details, outcome)
               VALUES (?, ?, 'leak_check', ?, 'searched')""",
            (datetime.now(UTC).isoformat(), admin, json.dumps({"run_id": run["id"], "by": admin, "kind": "access"})),
        ).lastrowid
        return run, row_id


def finish_access_test(run_id, row_id, status, results):
    """Store the self-test result and its counts in the audit row, in one transaction."""
    with _audit_catalog() as db:
        db.execute("""UPDATE leak_runs SET status = ?, finished_at = ?, results = ?
                      WHERE id = ? AND status = 'running'""",
                   (status, datetime.now(UTC).isoformat(), json.dumps(results), run_id))
        row = dict(db.execute("SELECT * FROM leak_runs WHERE id = ?", (run_id,)).fetchone())
        details = {"run_id": run_id, "by": row["started_by"], "kind": "access", "status": row["status"],
                   **{key: results[key] for key in ("users", "files", "queries")},
                   "failures": len(results["failures"])}
        db.execute("UPDATE audit SET details = ? WHERE id = ? AND action = 'leak_check'", (json.dumps(details), row_id))
        return row


def begin_leak_run(kind, started_by, model, excerpts):
    with _audit_catalog() as db:
        return _begin_leak_run(db, kind, started_by, model, excerpts)


def _begin_leak_run(db, kind, started_by, model, excerpts):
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


def export_audit(username, start, end, label_start, label_end):
    """Audit rows from start to end (aware UTC datetimes, both included), oldest first.

    Records the export itself with the dates the admin picked and the exact instants used.
    """
    second = timedelta(seconds=1)
    with _audit_catalog() as db:
        # Stored times are UTC isoformat strings; the string range is widened by a second and
        # the exact bounds are applied after parsing, so fractional seconds compare correctly.
        rows = db.execute(
            """SELECT occurred_at, username, action, folder, name, new_folder, question, outcome, details
               FROM audit WHERE occurred_at >= ? AND occurred_at <= ? ORDER BY id""",
            ((start - second).isoformat(), (end + second).isoformat()),
        ).fetchall()
        entries = []
        for row in rows:
            entry = dict(row)
            try:
                moment = datetime.fromisoformat(entry["occurred_at"])
            except ValueError:
                raise AuditError(AUDIT_FAILURE) from None
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            if not start <= moment <= end:
                continue
            if entry["details"] is not None:
                entry["details"] = json.loads(entry["details"])
                if not isinstance(entry["details"], dict):
                    raise AuditError(AUDIT_FAILURE)
            entries.append(entry)
        db.execute("""INSERT INTO audit (occurred_at, username, action, details)
                      VALUES (?, ?, 'export', ?)""",
                   (datetime.now(UTC).isoformat(), username,
                    json.dumps({"start": label_start, "end": label_end, "from": start.isoformat(),
                                "to": end.isoformat(), "rows": len(entries)})))
        return entries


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
            """SELECT files.id AS file_id, folder, name, status, error, size_bytes, added_at, added_by,
                      overrides.grants AS override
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
    if not _schema_matches(db, "files", _FILES_SCHEMA):
        raise StoreError("Invalid Rightview catalog")
    return _validated_file_rows(db)


def _validated_file_rows(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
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
