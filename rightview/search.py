from . import access, index, store
from .lock import locked


def _allowed(username):
    return {
        row["id"]: row for row in store.ready_files()
        if access.may_read(username, f"{row['folder']}/{row['name']}")
    }


@locked
def search(username, query, embedder, limit=5):
    allowed = _allowed(username)
    if not allowed:
        return []
    hits = index.search(embedder.embed_query(query), list(allowed), limit)
    current = _allowed(username)
    results = []
    for hit in hits:
        row = current.get(hit["file_id"])
        if row is None or row["fingerprint"] != hit["fingerprint"]:
            continue
        results.append({
            "file_id": row["id"], "folder": row["folder"], "name": row["name"],
            "page": hit["page"], "chunk_no": hit["chunk_no"], "text": hit["text"],
            "score": 1.0 - hit["_distance"],
        })
    return results
