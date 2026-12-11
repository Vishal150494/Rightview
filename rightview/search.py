import re

from . import access, accounts, index, store
from .lock import locked, shared_lock


def is_personal(question):
    return bool(re.search(r"\b(i|me|my|mine|myself)\b", question, re.IGNORECASE))


def named_employees(question, users):
    question = re.sub(r"[_\s-]+", " ", question)
    named = set()
    for user in users.values():
        folder = user["employee_folder"]
        if folder:
            name = re.sub(r"[_\s-]+", " ", folder)
            if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", question, re.IGNORECASE):
                named.add(folder)
    return named


def allowed_files(username, query, personal, named):
    if personal:
        users = accounts.all_users()
        if username not in users:
            return {}
        owners = named_employees(query, users) if named is None else set(named)
        owners.add(users[username]["employee_folder"])
        owners.add(None)  # Shared documents still require normal read access.

    allowed = {}
    for row in store.ready_files():
        path = f"{row['folder']}/{row['name']}"
        if access.may_read(username, path, row["override"]) and (not personal or access.personal_owner(path) in owners):
            allowed[row["id"]] = row
    return allowed


def _has_read_grant(username):
    overrides = ((f"{row['folder']}/{row['name']}", row["override"])
                 for row in store.ready_files() if row["override"] is not None)
    return access.has_read_grant(username, overrides)


def search(username, query, embedder, limit=5, personal=False, named=()):
    # Skip embedding for unknown users. File permissions are decided under the lock.
    if not _has_read_grant(username):
        return []
    vector = embedder.embed_query(query)
    hits, _ = retrieve(username, query, vector, limit, personal, named)
    return hits


@locked
def retrieve(username, query, vector, limit, personal, named):
    """Return checked hits and their catalog snapshot for answer-time verification."""
    allowed = allowed_files(username, query, personal, named)
    if not allowed:
        return [], {}
    hits = index.search(vector, list(allowed), limit)
    current = allowed_files(username, query, personal, named)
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
    return results, current


def _retrieval_counts(hits, catalog, floor):
    return {
        "scope_file_count": len(catalog),
        "excluded_chunk_count": sum(row["chunk_count"] for row in store.ready_chunk_counts()
                                    if row["id"] not in catalog),
        "below_floor_count": sum(hit["score"] < floor for hit in hits),
    }


@locked
def retrieve_with_counts(username, query, vector, limit, personal, named, floor):
    hits, catalog = retrieve(username, query, vector, limit, personal, named)
    return hits, catalog, _retrieval_counts(hits, catalog, floor)


def _search_with_counts(username, query, embedder, personal, floor):
    with shared_lock:
        if not _has_read_grant(username):
            return [], _retrieval_counts([], {}, floor)
    vector = embedder.embed_query(query)
    hits, _, counts = retrieve_with_counts(username, query, vector, 5, personal, None, floor)
    return hits, counts


def audited_search(username, query, embedder, personal, floor):
    row_id = store.begin_question(username, query, personal)
    try:
        hits, counts = _search_with_counts(username, query, embedder, personal, floor)
    except Exception:
        store.finish_question(row_id, "failed", sent_files=None, scope_file_count=None,
                              excluded_chunk_count=None, below_floor_count=None, cited_files=[])
        raise
    store.finish_question(row_id, "searched", sent_files=hits, cited_files=[], **counts)
    return hits
