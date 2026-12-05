import ollama
import pytest

from rightview import store
from rightview.documents import chunk_pages, extract_pages
from rightview.embeddings import OllamaEmbedder
from rightview.search import search
from scripts.setup_demo import setup


@pytest.mark.ollama
def test_real_ollama(tmp_path, monkeypatch, capsys, credentials):
    client = ollama.Client(host="http://127.0.0.1:11434")
    try:
        models = client.list().models
    except Exception:
        pytest.fail("Cannot list local models. Check that Ollama is running on port 11434.", pytrace=False)
    if not any(m.model in ("nomic-embed-text", "nomic-embed-text:latest") for m in models):
        pytest.fail("Install nomic-embed-text locally before running this test.", pytrace=False)

    monkeypatch.setenv("RIGHTVIEW_DATA_DIR", str(tmp_path / "store"))
    embedder = OllamaEmbedder(client)
    setup(embedder)
    ids = {row["name"][:2]: row["id"] for row in store.ready_files()}
    assert set(ids) == {f"{n:02}" for n in range(1, 9)}
    numbers = {file_id: number for number, file_id in ids.items()}

    def ranked(user, query, label, limit):
        hits = search(user, query, embedder, limit=limit)
        scores = ", ".join(
            f"file_id={h['file_id']} (demo {numbers[h['file_id']]}) score={h['score']:.6f}"
            for h in hits[:3]
        )
        with capsys.disabled():
            print(f"\n{user} | {label} | {scores or 'no hits'}")
        return [h["file_id"] for h in hits]

    for user, query, expected in [
        ("rohan", "How many earned leave days do I get per year?", "01"),
        ("rohan", "What is the daily meal limit when travelling?", "02"),
        ("meera", "What is Ananya Rao's net pay for October?", "04"),
    ]:
        assert ids[expected] in ranked(user, query, query, 3)

    forbidden = {ids[n] for n in ("04", "06", "07", "08")}
    for number in ("04", "06", "07", "08"):
        pages = extract_pages(store.read_bytes(ids[number]))
        full_text = " ".join(text for _, text in pages)
        queries = dict.fromkeys([full_text, *(chunk.text for chunk in chunk_pages(pages))])
        for i, query in enumerate(queries):
            hits = ranked("rohan", query, f"exact text {number}, query {i + 1}", 100)
            assert forbidden.isdisjoint(hits)
