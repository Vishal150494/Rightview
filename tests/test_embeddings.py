import math
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rightview.embeddings import EmbeddingError, FakeEmbedder, OllamaEmbedder


def test_fixed_word_buckets_and_counts():
    embedder = FakeEmbedder()
    vector = embedder.embed_query("Leave, leave policy policy policy LEAVE leave.")
    assert len(vector) == embedder.dimension == 256
    assert [(i, value) for i, value in enumerate(vector) if value] == [
        (130, 0.6), (175, 0.8),
    ]


def test_fake_similarity_and_batch():
    embedder = FakeEmbedder()
    texts = ["annual leave policy", "leave policy", "steel invoice"]
    vectors = embedder.embed_documents(texts)
    assert vectors == [embedder.embed_documents([text])[0] for text in texts]
    assert vectors == [FakeEmbedder().embed_query(text) for text in texts]
    assert all(math.hypot(*v) == pytest.approx(1) for v in vectors)
    query, similar, unrelated = vectors
    assert math.sumprod(query, similar) > math.sumprod(query, unrelated)


def test_wordless_text_has_a_fixed_unit_vector():
    embedder = FakeEmbedder()
    vector = embedder.embed_query("")
    assert vector == embedder.embed_query("  !? ... ")
    assert len(vector) == 256
    assert math.hypot(*vector) == pytest.approx(1)


def test_ollama_prefixes_and_batch():
    client = Mock()
    embedder = OllamaEmbedder(client)
    assert not client.mock_calls
    first, second = [1.0] * 768, [2.0] * 768
    client.embed.return_value = SimpleNamespace(embeddings=[first, second])
    assert embedder.embed_documents(["one", "two"]) == [first, second]
    client.embed.assert_called_once_with(
        model="nomic-embed-text", input=["search_document: one", "search_document: two"]
    )
    client.embed.reset_mock()
    client.embed.return_value = SimpleNamespace(embeddings=[second])
    result = embedder.embed_query("three")
    assert result == second
    assert len(result) == embedder.dimension == 768
    client.embed.assert_called_once_with(model="nomic-embed-text", input=["search_query: three"])


@pytest.mark.parametrize("response", [
    ConnectionError("private material"),
    SimpleNamespace(embeddings=[]),
    SimpleNamespace(embeddings=[[1.0] * 767]),
    SimpleNamespace(embeddings=[[0.0] * 768]),
    SimpleNamespace(embeddings=[[float("nan")] * 768]),
    SimpleNamespace(embeddings=[["private material"] * 768]),
    None,
], ids=["connection", "count", "dimension", "zero", "nonfinite", "nonnumeric", "missing"])
def test_ollama_errors_hide_input(response):
    client = Mock()
    client.embed.side_effect = [response]
    with pytest.raises(EmbeddingError) as error:
        OllamaEmbedder(client).embed_query("private material")
    assert "private material" not in str(error.value)
