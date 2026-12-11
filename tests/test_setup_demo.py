import shutil
from hashlib import sha256
from unittest.mock import Mock

import pytest

from rightview import store
from rightview.embeddings import FakeEmbedder
from scripts import setup_demo
from test_documents import text_pdf
from test_store import audit_rows, root


pytestmark = pytest.mark.usefixtures("credentials")


def disk(root):
    # Compare every file without retaining account database bytes in test locals.
    return {p: sha256(p.read_bytes()).digest() for p in root.rglob("*") if p.is_file()}


def test_setup_and_repeat(root, capsys, monkeypatch):
    setup_demo.main(["--embedder", "fake"])
    lines = capsys.readouterr().out.splitlines()
    assert "Loaded 8, skipped 0, replaced 0" in lines
    assert "ready 8, pending 0, unreadable 0, missing 0, changed 0" in lines
    assert lines[-5:] == ["admin 0", "rohan 4", "ananya 4", "meera 6", "finance_user 5"]
    assert len(store.ready_files()) == 8
    assert sorted((row["action"], row["file_id"]) for row in audit_rows(root)) == sorted(
        ("add", row["id"]) for row in store.ready_files()
    )
    before = disk(root)
    for method in ("embed_documents", "embed_query"):
        monkeypatch.setattr(FakeEmbedder, method, Mock(side_effect=AssertionError))
    setup_demo.main(["--embedder", "fake"])
    assert "Loaded 0, skipped 8, replaced 0" in capsys.readouterr().out
    unchanged = disk(root) == before
    assert unchanged, "Repeated demo setup changed stored files"


def test_edited_demo_replaces_same_id(root, tmp_path, monkeypatch, capsys):
    demo = shutil.copytree(setup_demo.DEMO, tmp_path / "demo")
    monkeypatch.setattr(setup_demo, "DEMO", demo)
    setup_demo.main(["--embedder", "fake"])
    original = next(row for row in store.ready_files() if row["name"].startswith("08"))
    updated = text_pdf(["edited demo invoice"])
    (demo / original["folder"] / original["name"]).write_bytes(updated)
    setup_demo.main(["--embedder", "fake"])
    output = capsys.readouterr().out
    assert "Loaded 0, skipped 7, replaced 1" in output
    assert "edited demo invoice" not in output
    assert len(store.ready_files()) == 8
    assert store.read_bytes(original["id"]) == updated


def test_other_dimension_stops_before_repairs(root, monkeypatch, capsys):
    setup_demo.main(["--embedder", "fake"])
    (root / "files" / "orphan.tmp").write_bytes(b"keep")
    before = disk(root)
    monkeypatch.setattr(FakeEmbedder, "dimension", 768)
    with pytest.raises(SystemExit) as error:
        setup_demo.main(["--embedder", "fake"])
    assert error.value.code != 0
    message = capsys.readouterr().err.lower()
    assert "delete" in message and "data folder" in message and "run again" in message
    assert "demo data only" in message
    assert "real store" in message and "re-index" in message and "do not delete" in message
    unchanged = disk(root) == before
    assert unchanged, "Dimension mismatch changed stored files"
