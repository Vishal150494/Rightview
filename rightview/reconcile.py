from hashlib import sha256

from . import index, pipeline, store
from .embeddings import EmbeddingError
from .lock import locked


@locked
def reconcile(embedder):
    """Repair the store and index before accepting searches or file changes."""
    rows = store.all_files()
    index.drop_legacy_table()
    summary = index.chunk_summary()
    counts = dict(removed_files=0, removed_chunks=0, marked_missing=0, marked_changed=0,
                  rebuilt=0, indexed=0, marked_unreadable=0, embedding_errors=0)
    report = {"counts": counts, "embedding_errors": [], "missing": [], "changed": [],
              "unreadable": [], "pending": []}

    for name in store.stored_names() - {row["storage_name"] for row in rows}:
        store.remove_stored(name)
        counts["removed_files"] += 1

    for row in rows:
        file_id = row["id"]
        status = row["status"]
        total, fingerprints, distinct, label_hashes = summary.pop(file_id, (0, set(), 0, set()))
        try:
            fingerprint = sha256(store.read_bytes(file_id)).hexdigest()
        except FileNotFoundError:
            status = "missing"
        else:
            if fingerprint != row["fingerprint"]:
                status = "changed"

        if status in ("missing", "changed", "unreadable"):
            if total:
                index.delete_file(file_id)
                counts["removed_chunks"] += total
            if status != row["status"]:
                if status == "missing":
                    store.mark_missing(file_id)
                else:
                    store.mark_changed(file_id)
                counts["marked_" + status] += 1
            report[status].append(file_id)
            continue

        if status == "ready":
            label_hash = sha256(pipeline.file_label(row).encode("utf-8")).hexdigest()
            if (total == row["chunk_count"] == distinct and fingerprints == {row["fingerprint"]}
                    and label_hashes == {label_hash}):
                continue
            store.reset_pending(file_id)
            counts["rebuilt"] += 1

        # index_file removes any partial or stale chunks before publishing.
        counts["removed_chunks"] += total
        try:
            pipeline.index_file(file_id, embedder)
        except EmbeddingError:
            report["embedding_errors"].append(file_id)
            counts["embedding_errors"] += 1
        status = store.file_record(file_id)["status"]
        if status == "ready":
            counts["indexed"] += 1
        elif status == "unreadable":
            counts["marked_unreadable"] += 1
        if status != "ready":
            report[status].append(file_id)

    for file_id, (total, _, _, _) in summary.items():
        index.delete_file(file_id)
        counts["removed_chunks"] += total
    index.compact()
    return report
