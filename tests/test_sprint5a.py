import json
import os
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from rightview import access, accounts, answers, index, pipeline, search, server, store
from rightview.embeddings import FakeEmbedder
from rightview.models import FakeModel, quote_first
from test_access import SETTINGS, USERS
from test_ask_stream import events
from test_my import loaded
from test_search_api import sign_in
from test_store import audit_rows, legacy_files, root, snapshot


def file_id(number):
    return next(row["id"] for row in store.ready_files() if row["name"].startswith(f"{number:02}"))


def numbers(username, query, embedder, *, personal=False):
    return {int(hit["name"][:2]) for hit in search.search(
        username, query, embedder, limit=100, personal=personal)}


def test_access_keeps_raw_grants_and_user_snapshot():
    users = {name: {"roles": list(info["roles"]), "employee_folder": info["employee_folder"]}
             for name, info in USERS.items()}
    access.load_rules(SETTINGS, users)
    assert access._grant_rules[("Policies",)]["read"] == ["everyone"]
    assert access.is_admin("admin")
    users["rohan"]["roles"].append("Admin")
    assert not access.is_admin("rohan")


def test_catalog_accepts_new_audit_actions(root):
    store.ensure_catalog()
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        for action in ("remove", "override_set", "override_remove", "rules_reload", "audit_clear"):
            db.execute("INSERT INTO audit (occurred_at, username, action) VALUES (CURRENT_TIMESTAMP, 'admin', ?)",
                       (action,))
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6


def test_override_search_admin_cap_and_empty(loaded):
    policy = file_id(1)
    review = file_id(6)
    accounts.create_user("manager", os.environ["RIGHTVIEW_DEMO_PASSWORD"],
                         ["Management"], None)
    access.load_rules(SETTINGS, accounts.all_users())
    store.set_override("admin", policy, ["role:Management"])
    assert 1 not in numbers("rohan", "earned leave", loaded)
    assert 1 in numbers("manager", "earned leave", loaded)
    assert 1 not in numbers("admin", "earned leave", loaded)
    store.set_override("admin", review, ["everyone"])
    assert 6 not in numbers("admin", "performance review", loaded)
    store.set_override("admin", policy, [])
    assert all(1 not in numbers(user, "earned leave", loaded) for user in accounts.all_users())


def test_override_only_reader_and_personal_scope(loaded, tmp_path):
    policy, slip = file_id(1), file_id(4)
    accounts.create_user("outsider", os.environ["RIGHTVIEW_DEMO_PASSWORD"],
                         ["Employee"], None)
    rules = tmp_path / "rules.yaml"
    rules.write_text("Policies: {read: [role:HR], add: [role:HR]}\n", encoding="utf-8")
    access.load_rules(rules, accounts.all_users())
    assert not access.has_read_grant("outsider")
    store.set_override("admin", policy, ["user:outsider"])
    assert 1 in numbers("outsider", "earned leave", loaded)
    access.load_rules(SETTINGS, accounts.all_users())
    store.set_override("admin", slip, ["role:HR", "user:ananya", "role:Finance"])
    assert 4 in numbers("finance_user", "Ananya Rao net pay October", loaded)
    assert 4 not in numbers("finance_user", "my net pay October", loaded, personal=True)


def test_payslip_move_rechecks_user_grant(loaded):
    slip = file_id(5)
    with pytest.raises(access.OverrideGrantError, match="user:ananya"):
        store.set_override("admin", slip, ["user:ananya"])
    store.set_override("admin", slip, ["role:HR", "user:rohan"])
    pipeline.move("meera", slip, "HR/Payslips/Ananya", loaded)
    assert 5 not in numbers("rohan", "net pay October", loaded)
    assert 5 in numbers("meera", "net pay October", loaded)


@pytest.mark.parametrize("grants", [None, "everyone", [1], ["everyone", "everyone"],
                                    ["role:Unknown"], ["user:unknown"], ["everyone"] * 51])
def test_override_grants_rejected(root, grants):
    file = store.add("meera", "Policies", "x.pdf", b"x")
    with pytest.raises(access.OverrideGrantError):
        store.set_override("admin", file, grants)
    assert [r["action"] for r in audit_rows(root)] == ["add"]


def test_override_lifecycle_and_audit_rollback(root):
    file = store.add("meera", "HR", "x.pdf", b"one")
    store.set_override("admin", file, ["role:HR"])
    set_row = audit_rows(root)[-1]
    assert (set_row["username"], set_row["file_id"], set_row["folder"], set_row["name"]) == (
        "admin", file, "HR", "x.pdf")
    assert json.loads(set_row["details"]) == {"before": None, "after": ["role:HR"]}
    store.move("meera", file, "Policies")
    store.replace("meera", file, b"two")
    assert store.ready_files() == []
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        assert json.loads(db.execute("SELECT grants FROM overrides").fetchone()[0]) == ["role:HR"]
    for operation in (lambda: store.delete("meera", file), lambda: store.remove("admin", file)):
        with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
            db.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit
                          BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
        before = snapshot(root), audit_rows(root)
        with pytest.raises(sqlite3.IntegrityError):
            operation()
        assert (snapshot(root), audit_rows(root)) == before
        with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
            db.execute("DROP TRIGGER reject_audit")
    store.remove_override("admin", file)
    assert json.loads(audit_rows(root)[-1]["details"]) == {"before": ["role:HR"]}
    store.set_override("admin", file, [])
    # An override nobody reads also stops HR deleting it: changing a file needs read rights (D20).
    with pytest.raises(store.StoreError):
        store.delete("meera", file)
    store.set_override("admin", file, ["role:HR"])
    store.delete("meera", file)
    rows = audit_rows(root)
    assert [r["action"] for r in rows[-4:]] == ["override_remove", "override_set", "override_set", "delete"]
    assert json.loads(rows[-1]["details"]) == {"override": ["role:HR"]}
    assert snapshot(root) == ({}, {})


@pytest.mark.parametrize("action", ["set", "remove"])
def test_override_audit_failure_rolls_back(root, action):
    file = store.add("meera", "HR", "x.pdf", b"one")
    if action == "remove":
        store.set_override("admin", file, ["role:HR"])
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit
                      BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    before = audit_rows(root)
    with pytest.raises(sqlite3.IntegrityError):
        if action == "set":
            store.set_override("admin", file, ["everyone"])
        else:
            store.remove_override("admin", file)
    assert audit_rows(root) == before
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        row = db.execute("SELECT grants FROM overrides WHERE file_id=?", (file,)).fetchone()
    assert (json.loads(row[0]) if row else None) == (["role:HR"] if action == "remove" else None)


@pytest.mark.parametrize("status", ["ready", "unreadable", "missing"])
def test_admin_remove_any_status_no_chunks(root, status):
    from test_documents import text_pdf
    file = pipeline.add("meera", "HR", "x.pdf", text_pdf(["private"]), FakeEmbedder())
    if status != "ready":
        store._set_status(file, status)
    store.set_override("admin", file, ["role:HR"])
    before = audit_rows(root)
    for operation in (lambda: store.set_override("rohan", file, []),
                      lambda: store.remove_override("rohan", file),
                      lambda: store.remove("rohan", file)):
        with pytest.raises(store.StoreError):
            operation()
    assert audit_rows(root) == before
    pipeline.remove("admin", file)
    assert index.count(file) == 0 and snapshot(root) == ({}, {})
    row = audit_rows(root)[-1]
    assert (row["action"], row["username"], row["file_id"], row["folder"], row["name"]) == (
        "remove", "admin", file, "HR", "x.pdf")
    with pytest.raises(store.StoreError):
        store.remove("admin", file)


def test_override_in_unmapped_folder(root, tmp_path):
    from test_documents import text_pdf
    rules = tmp_path / "rules.yaml"
    rules.write_text("Unmapped: {add: [role:HR]}\n", encoding="utf-8")
    access.load_rules(rules, USERS)
    embedder = FakeEmbedder()
    file = pipeline.add("meera", "Unmapped", "x.pdf", text_pdf(["unmapped text"]), embedder)
    access.load_rules(SETTINGS, USERS)
    assert search.search("rohan", "unmapped", embedder) == []
    store.set_override("admin", file, ["role:Employee"])
    assert [hit["file_id"] for hit in search.search("rohan", "unmapped", embedder)] == [file]
    assert search.search("admin", "unmapped", embedder) == []


def test_override_revokes_ask_and_stream(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    policy = file_id(1)
    model = FakeModel(quote_first)
    def revoke(messages):
        store.set_override("admin", policy, [])
        return quote_first(messages)
    model.reply = revoke
    with TestClient(server.create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "rohan")
        result = client.post("/api/ask", json={"question": "earned leave days"}).json()
        assert result == {"answer": answers.REFUSAL, "refused": True, "sources": []}
        assert [row for row in audit_rows(store.data_dir()) if row["action"] == "question"][-1]["outcome"] == "revoked"
        store.remove_override("admin", policy)
        async def stream_revoke():
            store.set_override("admin", policy, [])
        model.before_fragment = stream_revoke
        model.reply = quote_first
        assert events(client.post("/api/ask/stream", json={"question": "earned leave days"}))[-1] == (
            "final", result)
        assert [row for row in audit_rows(store.data_dir()) if row["action"] == "question"][-1]["outcome"] == "revoked"


def test_sprint4_catalog_upgrades_once_at_startup(loaded):
    catalog = store.data_dir() / "catalog.sqlite3"
    files = snapshot(store.data_dir())[0]
    with closing(sqlite3.connect(catalog)) as db, db:
        legacy_files(db)
        db.execute("DROP TABLE audit")
        db.execute("DROP TABLE overrides")
        db.execute(store._AUDIT_SCHEMA_V1)
        db.execute("PRAGMA user_version = 0")
        db.execute("""INSERT INTO audit (id, occurred_at, username, action, file_id,
                      folder, name, fingerprint) VALUES (5, CURRENT_TIMESTAMP, 'meera',
                      'add', 1, 'Policies', 'x.pdf', 'fingerprint')""")
        db.execute("""INSERT INTO audit (id, occurred_at, username, action, question,
                      personal, outcome) VALUES (8, CURRENT_TIMESTAMP, 'rohan', 'question',
                      'leave?', 0, 'searched')""")
        db.execute("UPDATE sqlite_sequence SET seq=20 WHERE name='audit'")
    with TestClient(server.create_app(loaded, SETTINGS)):
        pass
    assert snapshot(store.data_dir())[0] == {
        file_id: {**row, "added_at": None, "added_by": None} if file_id != 1 else
        {**row, "added_at": audit_rows(store.data_dir())[0]["occurred_at"], "added_by": "meera"}
        for file_id, row in files.items()
    }
    rows = audit_rows(store.data_dir())
    assert [(row["id"], row["action"]) for row in rows] == [(5, "add"), (8, "question")]
    assert all(row["details"] is None for row in rows)
    with closing(sqlite3.connect(catalog)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
    store.set_override("admin", file_id(1), [])
    assert audit_rows(store.data_dir())[-1]["id"] == 21
    before = audit_rows(store.data_dir())
    with TestClient(server.create_app(loaded, SETTINGS)):
        pass
    assert audit_rows(store.data_dir()) == before
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute("PRAGMA user_version = 7")
    with pytest.raises(store.StoreError, match="Invalid Rightview catalog"), TestClient(
        server.create_app(loaded, SETTINGS)):
        pytest.fail("Server started with a future catalog")


@pytest.mark.parametrize("table", ["audit", "overrides", "leak_runs", "folders", "history"])
def test_invalid_schemas_stop_startup(loaded, table):
    catalog = store.data_dir() / "catalog.sqlite3"
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute(f"DROP TABLE {table}")
    with pytest.raises(store.StoreError, match="Invalid Rightview catalog"), TestClient(
        server.create_app(loaded, SETTINGS)):
        pytest.fail("Server started with an invalid schema")
