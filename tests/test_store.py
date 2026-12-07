import sqlite3
from contextlib import closing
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
    store.replace("meera", file_id, b"two")
    rows, files = snapshot(root)
    new = rows[file_id]["storage_name"]
    assert new != old["storage_name"]
    assert files == {new: b"two"}
    assert rows == {file_id: {**old, "storage_name": new, "fingerprint": sha256(b"two").hexdigest()}}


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
