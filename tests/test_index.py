from unittest.mock import Mock

import lancedb
import pyarrow as pa
import pytest

from rightview import index
from rightview.documents import Chunk
from rightview.embeddings import FakeEmbedder


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("RIGHTVIEW_DATA_DIR", str(tmp_path))
    return tmp_path


def add(file_id, text):
    vectors = FakeEmbedder().embed_documents([text])
    index.add_chunks(file_id, "version", [Chunk(1, 0, text)], vectors, label_hash="hash")


def test_schema_and_filtered_search(root):
    add(1, "leave policy")
    add(2, "private invoice")
    table = lancedb.connect(root / "index").open_table("chunks")
    assert table.schema == pa.schema([
        ("file_id", pa.int64()), ("page", pa.int32()), ("chunk_no", pa.int32()),
        ("text", pa.string()), ("fingerprint", pa.string()),
        ("label_hash", pa.string()),
        ("vector", pa.list_(pa.float32(), 256)),
    ])
    query = FakeEmbedder().embed_query("private invoice")
    hits = index.search(query, [1], 1)
    assert [hit["file_id"] for hit in hits] == [1]
    assert set(hits[0]) == {"file_id", "page", "chunk_no", "text", "fingerprint", "_distance"}
    index.delete_file(2)
    assert index.count(2) == 0
    assert index.count(1) == 1


@pytest.mark.parametrize("bad", [True, False, 1.0, "1", None])
def test_invalid_ids_never_reach_lance(root, monkeypatch, bad):
    connect = Mock()
    monkeypatch.setattr(lancedb, "connect", connect)
    for operation, args in [
        (index.count, (bad,)), (index.delete_file, (bad,)),
        (index.search, ([1.0], [1, bad], 5)),
        (index.add_chunks, (bad, "version", [Chunk(1, 0, "one")], [[1.0]])),
    ]:
        with pytest.raises((TypeError, ValueError)):
            operation(*args, **({"label_hash": "hash"} if operation is index.add_chunks else {}))
    connect.assert_not_called()


def test_empty_ids_skip_lance(root, monkeypatch):
    connect = Mock()
    monkeypatch.setattr(lancedb, "connect", connect)
    assert index.search([1.0], [], 5) == []
    connect.assert_not_called()


def test_dimension_mismatch_requires_rebuild(root):
    add(1, "one")
    with pytest.raises(ValueError, match="rebuilt"):
        index.add_chunks(2, "version", [Chunk(1, 0, "two")], [[1.0] * 768], label_hash="hash")
    with pytest.raises(ValueError, match="rebuilt"):
        index.search([1.0] * 768, [1], 5)
    assert index.count(1) == 1
    assert index.count(2) == 0
