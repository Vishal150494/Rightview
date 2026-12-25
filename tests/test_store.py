import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

import rightview.store as store
from rightview import access
from test_access import ADD, SETTINGS, USERS


@pytest.fixture
def root(tmp_path, monkeypatch):
    directory = tmp_path / "store"
    monkeypatch.setenv("RIGHTVIEW_DATA_DIR", str(directory))
    access.load_rules(SETTINGS, USERS)
    return directory


def snapshot(root):
    rows = {}
    catalog = root / "catalog.sqlite3"
    if catalog.exists():
        with closing(sqlite3.connect(catalog)) as db:
            db.row_factory = sqlite3.Row
            rows = {row["id"]: dict(row) for row in db.execute("SELECT * FROM files")}
    files = {p.name: p.read_bytes() for p in (root / "files").glob("*")}
    return rows, files


def audit_rows(root):
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM audit ORDER BY id")]


def legacy_files(db):
    """Put the files table back in its pre-v4 shape for startup tests."""
    db.execute("DROP TABLE IF EXISTS history")
    db.execute("DROP TABLE IF EXISTS folders")
    db.execute("ALTER TABLE files RENAME TO files_new")
    db.execute(store._FILES_SCHEMA_V3)
    columns = "id, folder, name, storage_name, fingerprint, status, chunk_count, error"
    db.execute(f"INSERT INTO files ({columns}) SELECT {columns} FROM files_new")
    db.execute("UPDATE sqlite_sequence SET seq = (SELECT seq FROM sqlite_sequence WHERE name = 'files_new') WHERE name = 'files'")
    db.execute("DROP TABLE files_new")


def test_fresh_audit_accepts_pending_and_all_question_outcomes(root):
    with store._catalog(create=True) as (db, _):
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
        insert = """INSERT INTO audit
            (occurred_at, username, action, question, personal, sent_files,
             scope_file_count, excluded_chunk_count, below_floor_count, cited_files, outcome)
            VALUES (CURRENT_TIMESTAMP, 'meera', 'question', 'Leave?', 0, '[]', 0, 0, 0, '[]', ?)"""
        for outcome in (None, "answered", "refused", "revoked", "failed", "stopped", "searched"):
            db.execute(insert, (outcome,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, ("unknown",))


@pytest.mark.parametrize("crash", [False, True])
def test_upgrade_v5_keeps_rows_and_counters(root, monkeypatch, crash):
    store.add("meera", "HR", "retained.pdf", b"content")
    row_id = store.begin_question("rohan", "Existing question", False)
    store.stop_question(row_id)
    store.clear_audit("admin", row_id - 1)
    store.begin_leak_run("quick", "admin", None, 0)
    path = root / "catalog.sqlite3"

    def data(db):
        return {table: db.execute(f"SELECT * FROM {table}").fetchall()
                for table in ("audit", "files", "folders", "overrides", "leak_runs", "sqlite_sequence")}

    connect = sqlite3.connect
    with closing(connect(path)) as db, db:
        db.execute("DROP TABLE IF EXISTS history")
        db.execute("PRAGMA user_version = 5")
        before = data(db)

    if crash:
        class Crash(BaseException):
            pass

        class InterruptedConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                cursor = super().execute(sql, parameters)
                if sql == "PRAGMA user_version = 6":
                    raise Crash
                return cursor

        with monkeypatch.context() as patch, pytest.raises(Crash):
            patch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, **kw, factory=InterruptedConnection))
            store.ensure_catalog()
        with closing(connect(path)) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 5
            assert db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'history'").fetchone() is None
            assert data(db) == before

    store.ensure_catalog()
    with closing(connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
        assert db.execute("SELECT * FROM history").fetchall() == []
        assert data(db) == before


def test_upgrade_pre_audit_preserves_existing_catalog(root):
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    before = snapshot(root)
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        legacy_files(db)
        db.execute("DROP TABLE IF EXISTS audit")
        db.execute("DROP TABLE overrides")
        db.execute("PRAGMA user_version = 0")
    store.ensure_catalog()
    assert store.file_record(file_id)["name"] == "x.pdf"
    assert audit_rows(root) == []
    rows, files = snapshot(root)
    assert rows == {file_id: {**before[0][file_id], "added_at": None, "added_by": None}}
    assert files == before[1]
    store.move("meera", file_id, "Policies")
    assert [row["action"] for row in audit_rows(root)] == ["move"]


def old_leak_runs(db):
    """Put back the leak_runs table of catalogs v3 and v4 (no 'access' kind), with one run in it."""
    db.execute("DROP TABLE leak_runs")
    db.execute(store._LEAK_RUNS_SCHEMA_V3)
    db.execute("""INSERT INTO leak_runs (id, kind, status, started_at, started_by, excerpts, results)
                  VALUES (7, 'quick', 'done', '2026-12-01T00:00:00+00:00', 'admin', 3, '[]')""")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("""INSERT INTO leak_runs (kind, status, started_at, started_by, excerpts, results)
                      VALUES ('access', 'done', 'x', 'admin', 0, '[]')""")


def check_leak_runs_upgraded(root):
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        assert [tuple(row) for row in db.execute("SELECT id, kind, status FROM leak_runs")] == [(7, "quick", "done")]
    run = store.begin_leak_run("access", "admin", None, 0)
    assert run["id"] == 8 and run["kind"] == "access"


def test_upgrade_v3_preserves_files_and_backfills_details(root):
    first = store.add("meera", "HR", "first.pdf", b"one")
    store.replace("meera", first, b"replacement")
    store.move("meera", first, "Policies")
    store.set_override("admin", first, ["role:HR"])
    store.mark_ready(first, store.file_record(first)["fingerprint"], 2)
    cleared = store.add("meera", "HR", "cleared.pdf", b"clear")
    missing = store.add("meera", "HR", "missing.pdf", b"gone")
    store.mark_missing(missing)
    (root / "files" / store.file_record(missing)["storage_name"]).unlink()
    before = snapshot(root)
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        legacy_files(db)
        db.execute("ALTER TABLE audit RENAME TO audit_new")
        db.execute(store._AUDIT_SCHEMA_V3)
        db.execute("INSERT INTO audit SELECT * FROM audit_new WHERE file_id <> ?", (cleared,))
        db.execute("DROP TABLE audit_new")
        db.execute("UPDATE audit SET username='finance_user' WHERE action='replace'")
        db.execute("UPDATE sqlite_sequence SET seq=40 WHERE name='audit'")
        db.execute("UPDATE sqlite_sequence SET seq=30 WHERE name='files'")
        old_leak_runs(db)
        db.execute("PRAGMA user_version = 3")
    history = audit_rows(root)
    replacement = next(row for row in history if row["action"] == "replace")
    missing_add = next(row for row in history if row["file_id"] == missing)
    store.ensure_catalog()
    rows, files = snapshot(root)
    assert rows == {
        first: {**before[0][first], "size_bytes": len(b"replacement"),
                "added_at": replacement["occurred_at"], "added_by": "finance_user"},
        cleared: {**before[0][cleared], "size_bytes": len(b"clear"), "added_at": None, "added_by": None},
        missing: {**before[0][missing], "size_bytes": None,
                  "added_at": missing_add["occurred_at"], "added_by": "meera"},
    }
    assert files == before[1]
    assert store.access_files()[0]["override"] == ["role:HR"]
    assert audit_rows(root) == history
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
    assert store.add("meera", "HR", "new.pdf", b"new") == 31
    assert audit_rows(root)[-1]["id"] == 41
    check_leak_runs_upgraded(root)


def test_upgrade_v4_keeps_every_row_and_allows_export(root):
    first = store.add("meera", "HR", "first.pdf", b"one")
    store.set_override("admin", first, ["role:HR"])
    store.create_folder("meera", "HR/Empty")
    store.export_audit("admin", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC), "2026-01-01", "2026-01-01")
    before = snapshot(root)
    folders = store.created_folders()
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("DROP TABLE history")
        db.execute("DELETE FROM audit WHERE action = 'export'")
        db.execute("ALTER TABLE audit RENAME TO audit_new")
        db.execute(store._AUDIT_SCHEMA_V4)
        db.execute("INSERT INTO audit SELECT * FROM audit_new")
        db.execute("DROP TABLE audit_new")
        db.execute("UPDATE sqlite_sequence SET seq=40 WHERE name='audit'")
        db.execute("ALTER TABLE folders RENAME TO folders_new")
        db.execute(store._FOLDERS_SCHEMA_V4)
        db.execute("INSERT INTO folders SELECT path, created_by, created_at FROM folders_new")
        db.execute("DROP TABLE folders_new")
        old_leak_runs(db)
        db.execute("PRAGMA user_version = 4")
        for action in ("export", "user_add", "password_change"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("INSERT INTO audit (occurred_at, username, action) VALUES ('x', 'admin', ?)", (action,))
    history = audit_rows(root)
    with pytest.raises(store.StoreError, match="Invalid Rightview catalog"):
        store.file_record(first)
    store.ensure_catalog()
    assert snapshot(root) == before
    assert store.created_folders() == folders
    assert store.access_files()[0]["override"] == ["role:HR"]
    assert audit_rows(root) == history
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
        assert [tuple(row) for row in db.execute("SELECT path, readers, everyone, adders FROM folders")] == [
            ("HR/Empty", None, None, None)]
    assert store.top_folder_rules() == []
    store.export_audit("admin", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 3, tzinfo=UTC), "2026-01-01", "2026-01-02")
    assert audit_rows(root)[-1]["id"] == 41 and audit_rows(root)[-1]["action"] == "export"
    store.record_user_action("admin", "user_add", "kiran")
    assert audit_rows(root)[-1]["action"] == "user_add"
    check_leak_runs_upgraded(root)


@pytest.mark.parametrize("version", [3, 4, 5, 6])
def test_unexpected_files_schema_is_rejected(root, version):
    store.ensure_catalog()
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        if version == 3:
            legacy_files(db)
        if version < 6:
            db.execute("DROP TABLE IF EXISTS history")
            db.execute(f"PRAGMA user_version = {version}")
        db.execute("ALTER TABLE files ADD COLUMN unexpected TEXT")
    with pytest.raises(store.StoreError, match="Invalid Rightview catalog"):
        store.ensure_catalog()


def test_file_action_history(root):
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    store.replace("meera", file_id, b"two")
    store.move("meera", file_id, "Policies")
    refused(root, store.delete, "rohan", file_id)
    store.delete("meera", file_id)
    rows = audit_rows(root)
    first, second = (sha256(data).hexdigest() for data in (b"one", b"two"))
    assert [(r["action"], r["folder"], r["new_folder"], r["fingerprint"]) for r in rows] == [
        ("add", "HR", None, first),
        ("replace", "HR", None, second),
        ("move", "HR", "Policies", second),
        ("delete", "Policies", None, second),
    ]
    for row in rows:
        assert (row["username"], row["file_id"], row["name"]) == ("meera", file_id, "x.pdf")
        assert datetime.fromisoformat(row["occurred_at"]).utcoffset() == timedelta(0)
        assert row["question"] is row["outcome"] is None


@pytest.mark.parametrize("action", ["add", "replace", "delete", "move", "folder"])
def test_audit_failure_rolls_back_catalog_change(root, action):
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    before = snapshot(root)[0], audit_rows(root)
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit
                      BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    operations = {
        "add": lambda: store.add("meera", "HR", "y.pdf", b"two"),
        "replace": lambda: store.replace("meera", file_id, b"two"),
        "delete": lambda: store.delete("meera", file_id),
        "move": lambda: store.move("meera", file_id, "Policies"),
        "folder": lambda: store.create_folder("meera", "HR/New"),
    }
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        operations[action]()
    assert (snapshot(root)[0], audit_rows(root)) == before
    assert store.read_bytes(file_id) == b"one"
    assert store.created_folders() == {}


def refused(root, operation, *args):
    before = snapshot(root)
    with pytest.raises(store.StoreError) as error:
        operation(*args)
    assert snapshot(root) == before
    return str(error.value)


@pytest.mark.parametrize("username", USERS)
@pytest.mark.parametrize("folder, writers", ADD.items())
def test_permissions(root, username, folder, writers):
    if username in writers:
        file_id = store.add(username, folder, "x.pdf", b"one")
        store.replace(username, file_id, b"two")
        store.move(username, file_id, folder + "sub")
        store.delete(username, file_id)
        assert snapshot(root) == ({}, {})
    else:
        refused(root, store.add, username, folder, "x.pdf", b"one")
        if writers:
            file_id = store.add(next(iter(writers)), folder, "x.pdf", b"one")
            refused(root, store.replace, username, file_id, b"two")
            refused(root, store.delete, username, file_id)
            refused(root, store.move, username, file_id, "Policies")


@pytest.mark.parametrize("operation, args", [
    (store.replace, (b"new",)),
    (store.delete, ()),
    (store.move, ("Policies",)),
])
def test_unknown_and_forbidden_are_indistinguishable(root, operation, args):
    file_id = store.add("finance_user", "Finance", "private.pdf", b"one")
    forbidden = refused(root, operation, "meera", file_id, *args)
    assert refused(root, operation, "meera", file_id + 1, *args) == forbidden


@pytest.mark.parametrize("name", [
    "", ".", "..", "x", "x.txt", "x.pdf.exe", "x.pdf ", "sub/x.pdf",
    r"sub\x.pdf", "../x.pdf", "/x.pdf", "C:x.pdf", "bad\x00.pdf", None,
])
def test_invalid_name_before_any_write(root, name):
    refused(root, store.add, "meera", "HR", name, b"one")
    assert not root.exists()


@pytest.mark.parametrize("folder", ["HR/../Policies", "HR/./A", "HR//A", "/HR", "C:/HR",
                                    "HR/bad\x00", "demo/HR", "Unmapped", None])
def test_invalid_or_unmapped_folder(root, folder):
    refused(root, store.add, "meera", folder, "x.pdf", b"one")
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    refused(root, store.move, "meera", file_id, folder)


def test_bytes_required(root):
    refused(root, store.add, "meera", "HR", "x.pdf", "text")
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    refused(root, store.replace, "meera", file_id, None)


def test_add_catalog_and_opaque_storage(root):
    file_id = store.add("meera", "HR\\Reviews/", "review.PdF", b"one")
    rows, files = snapshot(root)
    assert isinstance(file_id, int)
    storage_name = rows[file_id]["storage_name"]
    assert "review" not in storage_name.lower()
    assert files == {storage_name: b"one"}
    assert rows[file_id] == {
        "id": file_id, "folder": "HR/Reviews", "name": "review.PdF",
        "storage_name": storage_name, "fingerprint": sha256(b"one").hexdigest(),
        "status": "pending", "chunk_count": 0, "error": None,
        "size_bytes": 3, "added_by": "meera", "added_at": audit_rows(root)[0]["occurred_at"],
    }


def test_duplicate_add_and_move_refused(root):
    store.add("meera", "HR/Reviews", "x.pdf", b"one")
    refused(root, store.add, "meera", "HR\\Reviews/", "x.pdf", b"two")
    other = store.add("meera", "Policies", "x.pdf", b"two")
    refused(root, store.move, "meera", other, "HR/Reviews/")


def test_replace_keeps_id_and_resets_index_state(root):
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    old = snapshot(root)[0][file_id]
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("UPDATE files SET status='unreadable', error='blank'")
    store.replace("meera", file_id, b"replacement")
    rows, files = snapshot(root)
    new = rows[file_id]["storage_name"]
    assert new != old["storage_name"]
    assert files == {new: b"replacement"}
    assert rows == {file_id: {**old, "storage_name": new, "fingerprint": sha256(b"replacement").hexdigest(),
                              "size_bytes": len(b"replacement"), "added_at": audit_rows(root)[-1]["occurred_at"]}}


def test_move_only_changes_folder_and_requires_both_permissions(root):
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    refused(root, store.move, "meera", file_id, "Finance")
    refused(root, store.move, "finance_user", file_id, "Finance")
    rows, files = snapshot(root)
    store.move("meera", file_id, "Policies/")
    rows[file_id]["folder"] = "Policies"
    assert snapshot(root) == (rows, files)


def test_changes_use_current_folder_permissions(root, tmp_path):
    file_id = store.add("meera", "HR", "x.pdf", b"one")
    store.move("meera", file_id, "Policies")
    rules = tmp_path / "rules.yaml"
    rules.write_text("HR: {add: [role:HR]}\nPolicies: {add: [role:Finance]}\n")
    access.load_rules(rules, USERS)
    refused(root, store.replace, "meera", file_id, b"two")
    refused(root, store.delete, "meera", file_id)
    # Add rights without read rights are not enough to change a file (D20).
    refused(root, store.replace, "finance_user", file_id, b"two")
    refused(root, store.delete, "finance_user", file_id)
    rules.write_text("HR: {add: [role:HR]}\nPolicies: {read: [role:Finance], add: [role:Finance]}\n")
    access.load_rules(rules, USERS)
    store.replace("finance_user", file_id, b"two")
    store.delete("finance_user", file_id)


def test_delete_does_not_reuse_id(root):
    old = store.add("meera", "HR", "x.pdf", b"one")
    store.delete("meera", old)
    assert snapshot(root) == ({}, {})
    assert store.add("meera", "HR", "x.pdf", b"one") != old


def test_identical_files_are_independent(root):
    first = store.add("meera", "HR", "x.pdf", b"same")
    second = store.add("finance_user", "Finance", "x.pdf", b"same")
    rows, files = snapshot(root)
    assert first != second
    assert len(files) == 2
    store.replace("meera", first, b"new")
    store.delete("meera", first)
    assert snapshot(root) == ({second: rows[second]}, {rows[second]["storage_name"]: b"same"})


def test_catalog_status_constraint(root):
    store.add("meera", "HR", "x.pdf", b"one")
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        for status in ("pending", "ready", "unreadable", "changed", "missing"):
            db.execute("UPDATE files SET status=?", (status,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE files SET status='other'")


def test_catalog_integrity_error_is_preserved(root):
    store.add("meera", "HR", "x.pdf", b"one")
    with pytest.raises(sqlite3.IntegrityError), store._catalog() as (db, _):
        db.execute("UPDATE files SET status='other'")
