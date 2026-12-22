from hashlib import sha256

from . import index, store
from .documents import UnreadableDocument, chunk_pages, extract_pages
from .lock import locked

CHUNK_FORMAT = 3  # 2: line breaks kept; 3: no line is split


@locked
def add(username, folder, name, data, embedder):
    file_id = store.add(username, folder, name, data)
    index_file(file_id, embedder)
    return file_id


@locked
def replace(username, file_id, data, embedder, *, name=None):
    store.replace(username, file_id, data, name=name)
    index_file(file_id, embedder)


@locked
def delete(username, file_id):
    store.delete(username, file_id)
    index.delete_file(file_id)


@locked
def remove(username, file_id):
    store.remove(username, file_id)
    index.delete_file(file_id)


@locked
def move(username, file_id, new_folder, embedder):
    store.move(username, file_id, new_folder)
    if store.file_record(file_id)["status"] == "ready":
        store.reset_pending(file_id)
    index_file(file_id, embedder)


def file_label(row):
    stem = row["name"][:-4].replace("_", " ")
    return f"{row['folder']} / {stem}"


def label_hash(row):
    """Changes with the label or the chunk text format, so reconcile re-indexes the file."""
    return sha256(f"{CHUNK_FORMAT}\n{file_label(row)}".encode("utf-8")).hexdigest()


@locked
def index_file(file_id, embedder):
    row = store.file_record(file_id)
    if row["status"] != "pending":
        return
    try:
        data = store.read_bytes(file_id)
    except FileNotFoundError:
        return
    fingerprint = row["fingerprint"]
    if sha256(data).hexdigest() != fingerprint:
        return
    try:
        chunks = chunk_pages(extract_pages(data))
    except UnreadableDocument as error:
        index.delete_file(file_id)
        store.mark_unreadable(file_id, fingerprint, str(error))
        return

    index.delete_file(file_id)
    label = file_label(row)
    vectors = embedder.embed_documents([f"{label}\n{chunk.text}" for chunk in chunks])
    index.add_chunks(file_id, fingerprint, chunks, vectors, label_hash=label_hash(row))
    if index.count(file_id) != len(chunks):
        raise RuntimeError("Indexed chunk count differs from the document")
    store.mark_ready(file_id, fingerprint, len(chunks))
