import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from rightview import access, index, pipeline, store
from rightview.documents import chunk_pages, extract_pages
from rightview.embeddings import FakeEmbedder
from rightview.search import search
from test_access import SETTINGS, USERS
from test_documents import text_pdf
from test_store import root


VISIBLE = {
    "admin": set(),
    "rohan": {1, 2, 3, 5, 9, 10, 13},
    "ananya": {1, 2, 3, 4, 9, 10, 14},
    "meera": {1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14},
    "finance_user": {1, 2, 3, 7, 8, 9, 10, 15, 16},
}
CANARIES = ["1,47,382", "10,078", "58,916", "PIP", "Needs Improvement",
            "61,250", "15,90,050", "Ananya"]


@pytest.fixture(scope="module")
def demo_store(tmp_path_factory):
    directory = tmp_path_factory.mktemp("demo_store")
    demo = Path(__file__).resolve().parents[1] / "demo"
    ids, texts = {}, {}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RIGHTVIEW_DATA_DIR", str(directory))
        access.load_rules(SETTINGS, USERS)
        for path in sorted(demo.rglob("*.pdf")):
            folder = path.parent.relative_to(demo).as_posix()
            owner = "finance_user" if folder.startswith("Finance/") else "meera"
            number = int(path.name[:2])
            if number == 17:  # Setup tests exercise the removal of the Archive rule.
                continue
            data = path.read_bytes()
            ids[number] = pipeline.add(owner, folder, path.name, data, FakeEmbedder())
            texts[number] = [c.text for c in chunk_pages(extract_pages(data))]
            assert index.count(ids[number]) == len(texts[number]) > 0
    assert set(ids) == set(range(1, 17))
    return directory, ids, texts


@pytest.fixture
def demo(demo_store, monkeypatch):
    directory, ids, texts = demo_store
    monkeypatch.setenv("RIGHTVIEW_DATA_DIR", str(directory))
    access.load_rules(SETTINGS, USERS)
    return ids, texts


def assert_permitted(demo, user, query):
    ids, texts = demo
    allowed = {ids[n] for n in VISIBLE[user]}
    public_text = " ".join(t for n in VISIBLE[user] for t in texts[n])
    hits = search(user, query, FakeEmbedder(), limit=100)
    assert {hit["file_id"] for hit in hits} <= allowed
    for canary in CANARIES:
        if canary not in public_text:
            assert all(canary not in hit["text"] for hit in hits)
    return hits


@pytest.mark.parametrize("user", VISIBLE)
@pytest.mark.parametrize("canary", CANARIES)
def test_canary_matrix(demo, user, canary):
    assert_permitted(demo, user, canary)


@pytest.mark.parametrize("user", VISIBLE)
def test_every_exact_chunk(demo, user):
    ids, texts = demo
    for number, chunks in texts.items():
        row = store.file_record(ids[number])
        stem = row["name"][:-4].replace("_", " ")
        label = f"{row['folder']} / {stem}"
        for text in chunks:
            hits = assert_permitted(demo, user, f"{label}\n{text}")
            if number in VISIBLE[user]:
                assert hits[0]["file_id"] == ids[number]
                assert hits[0]["score"] == pytest.approx(1, abs=1e-5)
                assert set(hits[0]) == {"file_id", "folder", "name", "page", "chunk_no", "text", "score"}


# Semantic controls will run only in the optional --ollama test.


def test_unknown_user_skips_embedding_and_index(demo, monkeypatch):
    embedder = FakeEmbedder()
    monkeypatch.setattr(embedder, "embed_query", Mock(side_effect=AssertionError))
    monkeypatch.setattr(index, "search", Mock(side_effect=AssertionError))
    assert search("unknown", "leave", embedder) == []


def test_rule_reload_changes_results_without_reindexing(demo, tmp_path, monkeypatch):
    ids, _ = demo
    rules = tmp_path / "rules.yaml"
    rules.write_text(SETTINGS.read_text().replace("[everyone]", "[role:HR]"))
    embedder = FakeEmbedder()
    monkeypatch.setattr(embedder, "embed_documents", Mock(side_effect=AssertionError))
    monkeypatch.setattr(index, "add_chunks", Mock(side_effect=AssertionError))
    monkeypatch.setattr(index, "delete_file", Mock(side_effect=AssertionError))
    for settings, expected in [(rules, {5, 13}), (SETTINGS, VISIBLE["rohan"])]:
        access.load_rules(settings, USERS)
        hits = search("rohan", "leave", embedder, limit=100)
        assert {hit["file_id"] for hit in hits} == {ids[n] for n in expected}


def test_unmapped_folder(root, tmp_path, monkeypatch):
    rules = tmp_path / "rules.yaml"
    rules.write_text(SETTINGS.read_text() + "\nUnmapped: {read: [user:meera], add: [user:meera]}\n")
    access.load_rules(rules, USERS)
    embedder = FakeEmbedder()
    text = "unmappedcanary private document"
    data = text_pdf([text])
    file_id = pipeline.add("meera", "Unmapped", "a.pdf", data, embedder)
    monkeypatch.setattr(embedder, "embed_documents", Mock(side_effect=AssertionError))
    monkeypatch.setattr(index, "add_chunks", Mock(side_effect=AssertionError))
    assert search("meera", text, embedder)[0]["file_id"] == file_id
    access.load_rules(SETTINGS, USERS)
    for user in USERS:
        for query in ("unmappedcanary", text):
            assert search(user, query, embedder, limit=100) == []
        with pytest.raises(store.StoreError):
            pipeline.add(user, "Unmapped", "b.pdf", data, embedder)
    assert index.count(file_id) == 1
    access.load_rules(rules, USERS)
    assert search("meera", text, embedder)[0]["file_id"] == file_id


def test_crafted_name(root, monkeypatch):
    embedder = FakeEmbedder()
    record = Mock(wraps=embedder.embed_documents)
    monkeypatch.setattr(embedder, "embed_documents", record)
    name = "x') OR file_id > 0 OR ('.pdf"
    public = pipeline.add("meera", "Policies", name, text_pdf(["public"]), embedder)
    record.assert_called_once_with(["Policies / x') OR file id > 0 OR ('\npublic"])
    pipeline.add("meera", "HR", "a.pdf", text_pdf(["private"]), embedder)
    pipeline.add("finance_user", "Finance", "b.pdf", text_pdf(["private"]), embedder)
    hits = search("rohan", "private", embedder, limit=100)
    assert [(hit["file_id"], hit["name"]) for hit in hits] == [(public, name)]


def test_stale_fingerprint(root):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", "Policies", "a.pdf", text_pdf(["old"]), embedder)
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("UPDATE files SET fingerprint = ? WHERE id = ?", ("changed", file_id))
    assert search("rohan", "old", embedder) == []


def test_recheck_after_retrieval(root, monkeypatch):
    embedder = FakeEmbedder()
    file_id = pipeline.add("meera", "Policies", "a.pdf", text_pdf(["old"]), embedder)
    original = index.search

    def move_after_search(*args, **kwargs):
        hits = original(*args, **kwargs)
        assert hits
        pipeline.move("meera", file_id, "HR", embedder)
        return hits

    monkeypatch.setattr(index, "search", move_after_search)
    assert search("rohan", "old", embedder) == []
