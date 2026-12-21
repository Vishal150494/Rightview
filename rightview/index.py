import warnings
from datetime import timedelta

import lancedb
import pyarrow as pa

from .lock import locked
from .store import data_dir


class DimensionMismatch(ValueError):
    pass


def _integer(value):
    if type(value) is not int:
        raise TypeError("File IDs must be integers")
    return value


def _schema(dimension):
    return pa.schema([
        ("file_id", pa.int64()),
        ("page", pa.int32()),
        ("chunk_no", pa.int32()),
        ("text", pa.string()),
        ("fingerprint", pa.string()),
        ("label_hash", pa.string()),
        ("vector", pa.list_(pa.float32(), dimension)),
    ])


def _table(dimension=None, *, create=False, drop_legacy=False):
    path = data_dir() / "index"
    if not create and not path.exists():
        return None
    db = lancedb.connect(path)
    if "chunks" not in db.list_tables().tables:
        if create:
            return db.create_table("chunks", schema=_schema(dimension))
        return None
    table = db.open_table("chunks")
    if "label_hash" not in table.schema.names:
        if create:
            raise RuntimeError("The index must be rebuilt before adding chunks.")
        if drop_legacy:
            db.drop_table("chunks")
        return None
    if dimension is not None and table.schema.field("vector").type != pa.list_(pa.float32(), dimension):
        raise DimensionMismatch("Embedding dimension differs. The index must be rebuilt.")
    return table


def check_dimension(dimension):
    _table(dimension)


def drop_legacy_table():
    _table(drop_legacy=True)


def add_chunks(file_id, fingerprint, chunks, vectors, *, label_hash):
    _integer(file_id)
    rows = [
        {"file_id": file_id, "page": chunk.page, "chunk_no": chunk.chunk_no,
         "text": chunk.text, "fingerprint": fingerprint, "label_hash": label_hash, "vector": vector}
        for chunk, vector in zip(chunks, vectors, strict=True)
    ]
    if rows:
        dimension = len(rows[0]["vector"])
        _table(dimension, create=True).add(rows)


def delete_file(file_id):
    condition = f"file_id = {_integer(file_id)}"
    table = _table()
    if table is not None:
        table.delete(condition)


def count(file_id):
    condition = f"file_id = {_integer(file_id)}"
    table = _table()
    return 0 if table is None else table.count_rows(condition)


def chunk_summary():
    table = _table()
    if table is None:
        return {}
    groups = {}
    columns = ["file_id", "fingerprint", "page", "chunk_no", "label_hash"]
    for row in table.search().select(columns).to_list():
        total, fingerprints, positions, label_hashes = groups.get(row["file_id"], (0, set(), set(), set()))
        fingerprints.add(row["fingerprint"])
        positions.add((row["page"], row["chunk_no"]))
        label_hashes.add(row["label_hash"])
        groups[row["file_id"]] = total + 1, fingerprints, positions, label_hashes
    return {key: (n, fingerprints, len(positions), label_hashes)
            for key, (n, fingerprints, positions, label_hashes) in groups.items()}


@locked
def compact():
    table = _table()
    if table is None:
        return
    # Start-up has exclusive access. Discard old versions and rewrite even sparse deletions.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", r"optimize\(cleanup_older_than=0\) removes every version", UserWarning)
        table.optimize(
            cleanup_older_than=timedelta(0),
            delete_unverified=True,
            compaction_options={"materialize_deletions_threshold": 0.0},
        )


def first_text(file_id):
    """The text of a file's first chunk (lowest page, then chunk number), or "" if it has none."""
    table = _table()
    if table is None:
        return ""
    rows = (table.search().where(f"file_id = {_integer(file_id)}")
            .select(["page", "chunk_no", "text"]).to_list())
    return min(rows, key=lambda row: (row["page"], row["chunk_no"]))["text"] if rows else ""


def search(vector, allowed_ids, limit):
    ids = [str(_integer(value)) for value in allowed_ids]
    if not ids:
        return []
    table = _table(len(vector))
    if table is None:
        return []
    return (
        table.search(vector)
        .distance_type("cosine")
        .where(f"file_id IN ({', '.join(ids)})", prefilter=True)
        .select(["file_id", "page", "chunk_no", "text", "fingerprint", "_distance"])
        .limit(limit)
        .to_list()
    )
