import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rightview import accounts, index, pipeline, server, store
from rightview.embeddings import FakeEmbedder
from rightview.reconcile import reconcile
from rightview.search import search
from test_access import SETTINGS, USERS
from test_documents import text_pdf
from test_reconcile import assert_complete, assert_stable
from test_store import root


HR = "HR/Reviews"
PUBLIC = "Policies"
OLD = ["oldcanary first page", "oldcanary second page"]
NEW = ["newcanary first page", "newcanary second page"]


class Crash(Exception):
    pass


def crash(*args, **kwargs):
    raise Crash


def after(patch, obj, name):
    original = getattr(obj, name)

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise Crash

    patch.setattr(obj, name, interrupted)


def inject(patch, point, embedder):
    if point == "partial":
        def partial(path, data):
            path.write_bytes(data[:10])
            raise Crash

        patch.setattr(store, "_write_temp", partial)
    elif point == "rename":
        after(patch, store, "_store_bytes")
    elif point in ("before_commit", "after_commit"):
        original = store._catalog

        @contextmanager
        def interrupted(*args, **kwargs):
            with original(*args, **kwargs) as connection:
                yield connection
                if point == "before_commit":
                    raise Crash
            raise Crash

        patch.setattr(store, "_catalog", interrupted)
    elif point == "extract":
        after(patch, pipeline, "extract_pages")
    elif point == "embed":
        after(patch, embedder, "embed_documents")
    elif point == "half":
        original = index.add_chunks

        def half(file_id, fingerprint, chunks, vectors, *, label_hash):
            assert len(chunks) == 2
            original(file_id, fingerprint, chunks[:1], vectors[:1], label_hash=label_hash)
            raise Crash

        patch.setattr(index, "add_chunks", half)
    elif point == "before_ready":
        patch.setattr(store, "mark_ready", crash)
    elif point == "ready":
        after(patch, store, "mark_ready")
    elif point == "before_unlink":
        patch.setattr(Path, "unlink", crash)
    elif point == "after_unlink":
        after(patch, Path, "unlink")
    elif point == "delete_chunks":
        after(patch, index, "delete_file")
    else:
        raise AssertionError(point)


def assert_audience(folder, pages):
    for username in USERS:
        visible = (folder == PUBLIC and username != "admin") or username == "meera"
        expected = sorted((folder, text) for text in pages) if visible else []
        for query in ["oldcanary", "newcanary", *OLD, *NEW]:
            hits = search(username, query, FakeEmbedder(), limit=100)
            assert sorted((h["folder"], h["text"]) for h in hits) == expected


def recover(root, folder, pages):
    reconcile(FakeEmbedder())
    assert_complete(root)
    assert_audience(folder, pages)
    assert_stable(root)


@pytest.mark.parametrize("point", [
    "partial", "rename", "before_commit", "after_commit", "extract", "embed",
    "half", "before_ready", "ready",
])
def test_add_crash(root, monkeypatch, point):
    embedder = FakeEmbedder()
    with monkeypatch.context() as patch, pytest.raises(Crash):
        inject(patch, point, embedder)
        pipeline.add("meera", HR, "a.pdf", text_pdf(NEW), embedder)
    assert_audience(HR, NEW if point == "ready" else [])
    recover(root, HR, [] if point in ("partial", "rename", "before_commit") else NEW)


@pytest.mark.parametrize("point", ["partial", "rename", "before_commit"])
def test_first_add_crash_keeps_empty_catalog_for_startup(root, credentials, monkeypatch, tmp_path, point):
    accounts.create_user("meera", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["HR"], None)
    rules = tmp_path / "rules.yaml"
    rules.write_text("HR: {read: [role:HR], add: [role:HR]}\n", encoding="utf-8")
    embedder = FakeEmbedder()
    with monkeypatch.context() as patch, pytest.raises(Crash):
        inject(patch, point, embedder)
        pipeline.add("meera", HR, "a.pdf", text_pdf(NEW), embedder)
    with TestClient(server.create_app(embedder, rules)):
        assert store.all_files() == []
        with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 5


def test_empty_catalog_file_recovers_at_startup(root, credentials, tmp_path):
    accounts.create_user("meera", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["HR"], None)
    rules = tmp_path / "rules.yaml"
    rules.write_text("HR: {read: [role:HR], add: [role:HR]}\n", encoding="utf-8")
    root.mkdir(parents=True, exist_ok=True)
    (root / "catalog.sqlite3").write_bytes(b"")
    with TestClient(server.create_app(FakeEmbedder(), rules)):
        assert store.all_files() == []
        with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 5


@pytest.mark.parametrize("catalog_format", ["zero-byte", "no-tables"])
def test_empty_catalog_with_two_files_stops_startup(root, credentials, tmp_path, catalog_format):
    accounts.create_user("meera", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["HR"], None)
    rules = tmp_path / "rules.yaml"
    rules.write_text("HR: {read: [role:HR], add: [role:HR]}\n", encoding="utf-8")
    embedder = FakeEmbedder()
    first_id = pipeline.add("meera", HR, "a.pdf", text_pdf(OLD), embedder)
    second_id = pipeline.add("meera", HR, "b.pdf", text_pdf(NEW), embedder)
    files = root / "files"
    stored = {name: (files / name).read_bytes() for name in store.stored_names()}
    chunks = index.chunk_summary()
    assert len(stored) == 2 and set(chunks) == {first_id, second_id}

    catalog = root / "catalog.sqlite3"
    catalog.write_bytes(b"")
    if catalog_format == "no-tables":
        with closing(sqlite3.connect(catalog)) as db:
            db.execute("VACUUM")
        assert catalog.stat().st_size > 0

    app = server.create_app(embedder, rules)
    with pytest.raises(store.StoreError, match="^Invalid Rightview catalog$"), TestClient(app):
        pytest.fail("Server started")
    assert {name: (files / name).read_bytes() for name in store.stored_names()} == stored
    assert index.chunk_summary() == chunks


@pytest.mark.parametrize("point", [
    "partial", "rename", "before_commit", "after_commit", "before_unlink",
    "after_unlink", "extract", "delete_chunks", "embed", "half", "before_ready", "ready",
])
def test_replace_crash(root, monkeypatch, point):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", HR, "a.pdf", text_pdf(OLD), embedder)
    data = text_pdf(NEW)
    with monkeypatch.context() as patch, pytest.raises(Crash):
        inject(patch, point, embedder)
        pipeline.replace("meera", file_id, data, embedder, name="new.pdf")
    old_current = point in ("partial", "rename", "before_commit")
    expected_name = "a.pdf" if old_current else "new.pdf"
    write = store.read_audit(action="add" if old_current else "replace")[0][0]
    expected = (expected_name, len(text_pdf(OLD) if old_current else data), write["occurred_at"], "meera")
    fields = ("name", "size_bytes", "added_at", "added_by")
    assert tuple(store.file_record(file_id)[field] for field in fields) == expected
    assert_audience(HR, OLD if old_current else NEW if point == "ready" else [])
    recover(root, HR, OLD if old_current else NEW)
    repaired = store.file_record(file_id)
    assert tuple(repaired[field] for field in fields) == expected


@pytest.mark.parametrize("point", ["before_commit", "after_commit", "after_unlink", "delete_chunks"])
def test_delete_crash(root, monkeypatch, point):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", HR, "a.pdf", text_pdf(OLD), embedder)
    with monkeypatch.context() as patch, pytest.raises(Crash):
        inject(patch, point, embedder)
        pipeline.delete("meera", file_id)
    pages = OLD if point == "before_commit" else []
    assert_audience(HR, pages)
    recover(root, HR, pages)


@pytest.mark.parametrize("source, destination", [(HR, PUBLIC), (PUBLIC, HR)])
@pytest.mark.parametrize("point", ["before_commit", "after_commit"])
def test_move_crash(root, monkeypatch, source, destination, point):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", source, "a.pdf", text_pdf(OLD), embedder)
    with monkeypatch.context() as patch, pytest.raises(Crash):
        inject(patch, point, embedder)
        pipeline.move("meera", file_id, destination, embedder)
    folder = source if point == "before_commit" else destination
    assert_audience(folder, OLD)
    recover(root, folder, OLD)


def test_move_after_interrupted_replace(root, monkeypatch):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", HR, "a.pdf", text_pdf(OLD), embedder)
    with monkeypatch.context() as patch, pytest.raises(Crash):
        inject(patch, "after_commit", embedder)
        pipeline.replace("meera", file_id, text_pdf(NEW), embedder)
    assert index.count(file_id) == 2
    assert_audience(HR, [])
    pipeline.move("meera", file_id, PUBLIC, embedder)
    assert_audience(PUBLIC, NEW)
    recover(root, PUBLIC, NEW)
