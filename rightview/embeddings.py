import math
import re
from hashlib import sha256

import ollama


class EmbeddingError(Exception):
    pass


class FakeEmbedder:
    dimension = 256

    def embed_query(self, text):
        counts = [0.0] * self.dimension
        for word in re.findall(r"\w+", text.lower()):
            bucket = sha256(word.encode("utf-8")).digest()[0]
            counts[bucket] += 1
        norm = math.hypot(*counts)
        if not norm:
            counts[0] = 1.0
            return counts
        return [count / norm for count in counts]

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


class OllamaEmbedder:
    dimension = 768

    def __init__(self, client=None):
        self.client = client

    def _embed(self, inputs):
        if not inputs:
            return []
        try:
            if self.client is None:
                self.client = ollama.Client(host="http://127.0.0.1:11434")
            response = self.client.embed(model="nomic-embed-text", input=inputs)
            vectors = [list(vector) for vector in response.embeddings]
            if len(vectors) != len(inputs):
                raise ValueError
            for vector in vectors:
                if len(vector) != self.dimension or not 0 < math.hypot(*vector) < math.inf:
                    raise ValueError
            return vectors
        except Exception:
            raise EmbeddingError("Could not obtain valid local embeddings") from None

    def embed_documents(self, texts):
        return self._embed(["search_document: " + text for text in texts])

    def embed_query(self, text):
        return self._embed(["search_query: " + text])[0]
