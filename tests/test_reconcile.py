import sqlite3
from contextlib import closing
from hashlib import sha256
from unittest.mock import Mock
from uuid import uuid4

import pytest

from rightview import index, pipeline, store
from rightview.documents import chunk_pages, extract_pages
from rightview.embeddings import EmbeddingError, FakeEmbedder
from rightview.reconcile import reconcile
from rightview.search import search
from test_documents import text_pdf
from test_store import root, snapshot


def add(name="a.pdf", pages=("one", "two")):
    return pipeline.add("meera", "Policies", name, text_pdf(pages), FakeEmbedder())


def disk(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def assert_stable(root):
    before = disk(root)
    embedder = FakeEmbedder()
    embedder.embed_documents = Mock(side_effect=AssertionError)
    report = reconcile(embedder)
    assert not any(report["counts"].values())
    assert disk(root) == before


def assert_complete(root):
    rows, files = snapshot(root)
    assert set(files) == {r["storage_name"] for r in rows.values()}
    expected = {}
    for file_id, row in rows.items():
        data = files[row["storage_name"]]
        fingerprint = sha256(data).hexdigest()
        assert row["fingerprint"] == fingerprint
        assert row["status"] == "ready"
        chunks = chunk_pages(extract_pages(data))
        assert len(chunks) == row["chunk_count"]
        stem = row["name"][:-4].replace("_", " ")
        label_hash = sha256(f"{row['folder']} / {stem}".encode("utf-8")).hexdigest()
        expected[file_id] = (len(chunks), {fingerprint}, len(chunks), {label_hash})
        hits = index.search(FakeEmbedder().embed_query("one"), [file_id], 100)
        assert sorted((h["page"], h["chunk_no"], h["text"]) for h in hits) == chunks
    assert index.chunk_summary() == expected


@pytest.mark.parametrize("exists", [True, False])
def test_empty_store(root, exists):
    if exists:
        root.mkdir()
    assert not any(reconcile(FakeEmbedder())["counts"].values())
    assert disk(root) == {}


@pytest.mark.parametrize("problem", ["garbage", "wrong_schema", "lookalike", "no_catalog", "index_only"])
def test_invalid_catalog_preserves_every_byte(root, problem):
    root.mkdir()
    catalog = root / "catalog.sqlite3"
    if problem == "index_only":
        (root / "index").mkdir()
        (root / "index" / "keep").write_bytes(b"index")
    else:
        (root / "files").mkdir()
        (root / "files" / "keep.tmp").write_bytes(b"keep")
    if problem == "garbage":
        catalog.write_bytes(b"not a database")
    if problem == "wrong_schema":
        with closing(sqlite3.connect(catalog)) as db:
            db.execute("CREATE TABLE files (id INTEGER PRIMARY KEY)")
    if problem == "lookalike":
        with closing(sqlite3.connect(catalog)) as db:
            db.execute("CREATE TABLE files (id, folder, name, storage_name, fingerprint, status, chunk_count, error)")
    before = disk(root)
    with pytest.raises(store.StoreError):
        reconcile(FakeEmbedder())
    assert disk(root) == before


@pytest.mark.parametrize("remains", ["stored", "temp", "index"])
def test_add_refuses_to_recreate_lost_catalog(root, remains):
    catalog = root / "catalog.sqlite3"
    if remains == "stored":
        store.add("meera", "HR", "a.pdf", b"first")
        store.add("meera", "HR", "b.pdf", b"second")
        catalog.unlink()
    elif remains == "temp":
        (root / "files").mkdir(parents=True)
        (root / "files" / "partial.tmp").write_bytes(b"partial")
    else:
        (root / "index").mkdir(parents=True)

    before = disk(root)
    paths = set(root.rglob("*"))
    with pytest.raises(store.StoreError):
        store.add("meera", "HR", "new.pdf", b"new")
    assert not catalog.exists()
    assert set(root.rglob("*")) == paths
    assert disk(root) == before
    with pytest.raises(store.StoreError):
        reconcile(FakeEmbedder())
    assert disk(root) == before


def test_add_in_existing_empty_directory(root):
    root.mkdir()
    file_id = store.add("meera", "HR", "a.pdf", b"first")
    assert store.read_bytes(file_id) == b"first"


def test_invalid_storage_reference_blocks_cleanup(root):
    add()
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("UPDATE files SET storage_name = '../outside'")
    before = disk(root)
    with pytest.raises(store.StoreError):
        reconcile(FakeEmbedder())
    assert disk(root) == before


def test_secure_delete(root):
    add()
    with store._catalog() as (db, _):
        assert db.execute("PRAGMA secure_delete").fetchone()[0] == 1


def test_orphans(root):
    keep = add()
    orphan = add("other.pdf")
    store.delete("meera", orphan)
    for name in ("unused", "partial.tmp"):
        (root / "files" / name).write_bytes(b"unused")
    report = reconcile(FakeEmbedder())
    assert report["counts"]["removed_files"] == 2
    assert report["counts"]["removed_chunks"] == 2
    assert set(index.chunk_summary()) == {keep}
    assert_complete(root)
    assert_stable(root)


@pytest.mark.parametrize("status", ["missing", "changed"])
def test_external_change_stays_hidden(root, status):
    file_id = add()
    row = store.file_record(file_id)
    path = root / "files" / row["storage_name"]
    original = path.read_bytes()
    if status == "missing":
        path.unlink()
    else:
        path.write_bytes(b"outside the pipeline")
    report = reconcile(FakeEmbedder())
    assert report[status] == [file_id]
    assert store.file_record(file_id)["status"] == status
    assert store.file_record(file_id)["fingerprint"] == row["fingerprint"]
    assert index.count(file_id) == 0
    assert search("meera", "one", FakeEmbedder()) == []
    assert_stable(root)
    path.write_bytes(original)
    assert reconcile(FakeEmbedder())[status] == [file_id]
    assert index.count(file_id) == 0


@pytest.mark.parametrize("damage", ["missing", "duplicate", "fingerprint"])
def test_rebuild_damaged_ready_file(root, damage):
    file_id = add()
    row = store.file_record(file_id)
    chunks = chunk_pages(extract_pages(store.read_bytes(file_id)))
    fingerprint = row["fingerprint"]
    if damage == "missing":
        chunks = chunks[:1]
    elif damage == "duplicate":
        chunks = [chunks[0], chunks[0]]
    else:
        fingerprint = "wrong"
    index.delete_file(file_id)
    vectors = FakeEmbedder().embed_documents([c.text for c in chunks])
    index.add_chunks(file_id, fingerprint, chunks, vectors,
                     label_hash=sha256(b"Policies / a").hexdigest())
    assert reconcile(FakeEmbedder())["counts"]["rebuilt"] == 1
    assert_complete(root)
    assert_stable(root)


def test_lost_index(root):
    add()
    add("b.pdf")
    (root / "index").rename(root / "lost-index")
    assert reconcile(FakeEmbedder())["counts"]["rebuilt"] == 2
    assert_complete(root)
    assert_stable(root)


def test_rebuild_ready_file_after_catalog_move(root):
    file_id = add()
    before = index.chunk_summary()[file_id]
    store.move("meera", file_id, "HR")
    assert store.file_record(file_id)["status"] == "ready"
    assert index.chunk_summary()[file_id] == before
    embedder = FakeEmbedder()
    embedder.embed_documents = Mock(wraps=embedder.embed_documents)
    assert reconcile(embedder)["counts"]["rebuilt"] == 1
    embedder.embed_documents.assert_called_once_with(["HR / a\none", "HR / a\ntwo"])
    assert_complete(root)
    assert_stable(root)


def test_unreadable_with_stray_chunks(root):
    file_id = add(pages=[""])
    chunks = chunk_pages([(1, "stray")])
    index.add_chunks(file_id, "old", chunks, FakeEmbedder().embed_documents(["stray"]), label_hash="old")
    report = reconcile(FakeEmbedder())
    assert report["unreadable"] == [file_id]
    assert store.file_record(file_id)["error"] == "no text found"
    assert index.count(file_id) == 0
    assert_stable(root)


def test_embedding_failure_continues_and_retries(root):
    first = store.add("meera", "HR", "a.pdf", text_pdf(["one"]))
    second = store.add("meera", "HR", "b.pdf", text_pdf(["two"]))
    embedder = FakeEmbedder()
    embedder.embed_documents = Mock(side_effect=[EmbeddingError("private"), [embedder.embed_query("two")]])
    report = reconcile(embedder)
    assert report["embedding_errors"] == report["pending"] == [first]
    assert "private" not in str(report)
    assert index.count(first) == 0
    assert store.file_record(second)["status"] == "ready"
    reconcile(FakeEmbedder())
    assert_complete(root)
    assert_stable(root)


@pytest.mark.parametrize("operation", ["delete", "replace"])
def test_old_text_leaves_disk(root, operation):
    canary = uuid4().hex
    file_id = add(pages=[canary])
    add("keep.pdf", [f"keep {i}" for i in range(12)])
    reconcile(FakeEmbedder())
    assert any(canary.encode() in data for data in disk(root).values())
    if operation == "delete":
        pipeline.delete("meera", file_id)
    else:
        pipeline.replace("meera", file_id, text_pdf(["new"]), FakeEmbedder())
    reconcile(FakeEmbedder())
    assert not any(canary.encode() in data for data in disk(root).values())
    assert_complete(root)
    assert_stable(root)
