from hashlib import sha256
from unittest.mock import Mock

import lancedb

import pytest

from rightview import index, pipeline, store
from rightview.embeddings import EmbeddingError, FakeEmbedder
from rightview.reconcile import reconcile
from rightview.search import search
from test_access import USERS
from test_documents import text_pdf
from test_store import audit_rows, root, snapshot


def test_add_and_delete(root):
    embedder = FakeEmbedder()
    data = text_pdf(["first", "second"])
    file_id = pipeline.add("meera", "HR", "a.pdf", data, embedder)
    row = snapshot(root)[0][file_id]
    assert store.read_bytes(file_id) == data
    assert row["status"] == "ready"
    assert row["chunk_count"] == index.count(file_id) == 2
    assert [dict(r) for r in store.ready_files()] == [
        {**{key: row[key] for key in ("id", "folder", "name", "fingerprint")}, "override": None}
    ]
    pipeline.delete("meera", file_id)
    assert index.count(file_id) == 0
    assert search("meera", "first", embedder) == []


def test_publish_requires_pending_and_matching_fingerprint(root):
    file_id = store.add("meera", "HR", "a.pdf", b"one")
    old = snapshot(root)[0][file_id]["fingerprint"]
    store.replace("meera", file_id, b"two")
    current = snapshot(root)[0][file_id]["fingerprint"]
    assert store.mark_ready(file_id, old, 1) is False
    assert store.mark_unreadable(file_id, old, "no text found") is False
    assert store.ready_files() == []
    assert store.mark_ready(file_id, current, 1) is True
    assert store.mark_unreadable(file_id, current, "no text found") is False
    assert store.mark_ready(file_id, current, 2) is False
    assert snapshot(root)[0][file_id]["chunk_count"] == 1


def test_unreadable_replacement(root):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", "HR", "a.pdf", text_pdf(["old"]), embedder)
    pipeline.replace("meera", file_id, text_pdf([""]), embedder)
    row = snapshot(root)[0][file_id]
    assert (row["status"], row["error"], row["chunk_count"]) == ("unreadable", "no text found", 0)
    assert index.count(file_id) == 0


def test_embedding_failure_removes_old_chunks(root, monkeypatch):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", "HR", "a.pdf", text_pdf(["old"]), embedder)
    monkeypatch.setattr(embedder, "embed_documents", Mock(side_effect=EmbeddingError))
    with pytest.raises(EmbeddingError):
        pipeline.replace("meera", file_id, text_pdf(["new"]), embedder)
    assert snapshot(root)[0][file_id]["status"] == "pending"
    assert index.count(file_id) == 0
    entries = audit_rows(root)
    assert [row["action"] for row in entries] == ["add", "replace"]
    reconcile(FakeEmbedder())
    assert store.file_record(file_id)["status"] == "ready"
    assert audit_rows(root) == entries


def test_incomplete_index_stays_pending(root, monkeypatch):
    file_id = store.add("meera", "HR", "a.pdf", text_pdf(["one"]))
    monkeypatch.setattr(index, "count", lambda _: 0)
    with pytest.raises(RuntimeError):
        pipeline.index_file(file_id, FakeEmbedder())
    assert snapshot(root)[0][file_id]["status"] == "pending"


@pytest.mark.parametrize("missing", [True, False])
def test_missing_or_changed_bytes_leave_everything_alone(root, missing):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", "HR", "a.pdf", text_pdf(["old"]), embedder)
    store.replace("meera", file_id, text_pdf(["new"]))
    path = root / "files" / snapshot(root)[0][file_id]["storage_name"]
    if missing:
        path.unlink()
    else:
        path.write_bytes(text_pdf(["changed"]))
    before = snapshot(root)
    pipeline.index_file(file_id, embedder)
    assert snapshot(root) == before
    assert index.count(file_id) == 1


def test_replace_and_move(root, monkeypatch):
    embedder = FakeEmbedder()
    record = Mock(wraps=embedder.embed_documents)
    monkeypatch.setattr(embedder, "embed_documents", record)
    file_id = pipeline.add("meera", "Policies", "Old_Policy.pdf", text_pdf(["oldcanary"]), embedder)
    record.assert_called_once_with(["Policies / Old Policy\noldcanary"])
    record.reset_mock()
    pipeline.replace("meera", file_id, text_pdf(["newcanary"]), embedder, name="New_Policy.PDF")
    record.assert_called_once_with(["Policies / New Policy\nnewcanary"])
    for user in USERS:
        for query in ("oldcanary", "newcanary"):
            expected = [] if user == "admin" else ["newcanary"]
            assert [hit["text"] for hit in search(user, query, embedder)] == expected
    def embed_pending(texts):
        assert store.file_record(file_id)["status"] == "pending"
        assert search("meera", "newcanary", embedder) == []
        return FakeEmbedder().embed_documents(texts)

    record.reset_mock()
    record.side_effect = embed_pending
    pipeline.move("meera", file_id, "HR", embedder)
    record.assert_called_once_with(["HR / New Policy\nnewcanary"])
    table = lancedb.connect(root / "index").open_table("chunks")
    assert table.search().select(["text", "label_hash"]).to_list() == [
        {"text": "newcanary", "label_hash": sha256(b"2\nHR / New Policy").hexdigest()},
    ]
    assert "label" not in table.schema.names
    assert [row["action"] for row in audit_rows(root)] == ["add", "replace", "move"]
    assert search("rohan", "newcanary", embedder) == []
    assert search("meera", "newcanary", embedder)[0]["folder"] == "HR"
