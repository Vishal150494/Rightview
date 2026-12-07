import re

from . import access, accounts, index, store
from .lock import locked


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
        if access.may_read(username, path) and (not personal or access.personal_owner(path) in owners):
            allowed[row["id"]] = row
    return allowed


def search(username, query, embedder, limit=5, personal=False, named=()):
    # Skip embedding for unknown users. File permissions are decided under the lock.
    if not access.has_read_grant(username):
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
