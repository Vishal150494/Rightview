import lancedb
import pyarrow as pa

from .store import data_dir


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
        ("vector", pa.list_(pa.float32(), dimension)),
    ])


def _table(dimension=None, *, create=False):
    db = lancedb.connect(data_dir() / "index")
    if "chunks" not in db.list_tables().tables:
        if create:
            return db.create_table("chunks", schema=_schema(dimension))
        return None
    table = db.open_table("chunks")
    if dimension is not None and table.schema.field("vector").type != pa.list_(pa.float32(), dimension):
        raise ValueError("Embedding dimension differs. The index must be rebuilt.")
    return table


def add_chunks(file_id, fingerprint, chunks, vectors):
    _integer(file_id)
    rows = [
        {"file_id": file_id, "page": chunk.page, "chunk_no": chunk.chunk_no,
         "text": chunk.text, "fingerprint": fingerprint, "vector": vector}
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
