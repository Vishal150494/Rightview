import shutil
from hashlib import sha256
from unittest.mock import Mock

import pytest

from rightview import access, accounts, pipeline, store
from rightview.embeddings import FakeEmbedder
from scripts import setup_demo
from test_access import SETTINGS, USERS
from test_documents import text_pdf
from test_store import audit_rows, root


pytestmark = pytest.mark.usefixtures("credentials")
ARCHIVE = "Archive/17_Bonus_Register_2025.pdf"


def rules_snapshot():
    return {folder: [access.rule_for(folder, permission) for permission in ("read", "add")]
            for folder in access.rule_folders()}


def assert_archive_unmapped():
    assert "Archive" not in access.rule_folders()
    for user in USERS:
        assert not access.may_add(user, "Archive")
        assert not access.may_read(user, ARCHIVE)


def disk(root):
    # Compare every file without retaining account database bytes in test locals.
    return {p: sha256(p.read_bytes()).digest() for p in root.rglob("*") if p.is_file()}


def test_setup_and_repeat(root, capsys, monkeypatch):
    access.load_rules(SETTINGS, USERS)
    expected_rules = rules_snapshot()
    setup_demo.main(["--embedder", "fake"])
    lines = capsys.readouterr().out.splitlines()
    assert "Loaded 17, skipped 0, replaced 0" in lines
    assert "ready 17, pending 0, unreadable 0, missing 0, changed 0" in lines
    assert lines[-5:] == ["admin 0", "rohan 7", "ananya 7", "meera 12", "finance_user 9"]
    assert len(store.ready_files()) == 17
    assert ARCHIVE in {f"{row['folder']}/{row['name']}" for row in store.ready_files()}
    assert rules_snapshot() == expected_rules
    assert_archive_unmapped()
    assert sorted((row["action"], row["file_id"]) for row in audit_rows(root)) == sorted(
        ("add", row["id"]) for row in store.ready_files()
    )
    before = disk(root)
    for method in ("embed_documents", "embed_query"):
        monkeypatch.setattr(FakeEmbedder, method, Mock(side_effect=AssertionError))
    load_rules = Mock(wraps=access.load_rules)
    monkeypatch.setattr(access, "load_rules", load_rules)
    setup_demo.main(["--embedder", "fake"])
    assert "Loaded 0, skipped 17, replaced 0" in capsys.readouterr().out
    load_rules.assert_called_once()
    assert_archive_unmapped()
    unchanged = disk(root) == before
    assert unchanged, "Repeated demo setup changed stored files"


@pytest.mark.parametrize("number", ["08", "17"])
def test_edited_demo_replaces_same_id(root, tmp_path, monkeypatch, capsys, number):
    demo = shutil.copytree(setup_demo.DEMO, tmp_path / "demo")
    monkeypatch.setattr(setup_demo, "DEMO", demo)
    setup_demo.main(["--embedder", "fake"])
    original = next(row for row in store.ready_files() if row["name"].startswith(number))
    updated = text_pdf(["edited demo invoice"])
    (demo / original["folder"] / original["name"]).write_bytes(updated)
    setup_demo.main(["--embedder", "fake"])
    output = capsys.readouterr().out
    assert "Loaded 0, skipped 16, replaced 1" in output
    assert "edited demo invoice" not in output
    assert len(store.ready_files()) == 17
    assert store.read_bytes(original["id"]) == updated
    assert_archive_unmapped()


def test_archive_add_failure_restores_rules(root, monkeypatch):
    access.load_rules(SETTINGS, USERS)
    expected_rules = rules_snapshot()
    add = pipeline.add

    def fail_in_archive(owner, folder, name, data, embedder):
        if folder == "Archive":
            assert owner == "meera" and access.may_add(owner, folder)
            assert not any(access.may_read(user, ARCHIVE) for user in USERS)
            assert len(store.ready_files()) == 16
            raise RuntimeError("test archive add failure")
        return add(owner, folder, name, data, embedder)

    monkeypatch.setattr(pipeline, "add", fail_in_archive)
    with pytest.raises(RuntimeError, match="test archive add failure"):
        setup_demo.main(["--embedder", "fake"])
    assert rules_snapshot() == expected_rules
    assert_archive_unmapped()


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


@pytest.mark.parametrize("number", ["08", "17"])
def test_changed_demo_file_hidden_by_override_is_skipped(root, tmp_path, monkeypatch, capsys, number):
    demo = shutil.copytree(setup_demo.DEMO, tmp_path / "demo")
    monkeypatch.setattr(setup_demo, "DEMO", demo)
    setup_demo.main(["--embedder", "fake"])
    original = next(row for row in store.ready_files() if row["name"].startswith(number))
    before = store.read_bytes(original["id"])
    access.load_rules(SETTINGS, accounts.all_users())
    store.set_override("admin", original["id"], [])
    (demo / original["folder"] / original["name"]).write_bytes(text_pdf(["edited demo invoice"]))
    capsys.readouterr()
    setup_demo.main(["--embedder", "fake"])
    output = capsys.readouterr().out
    assert f"Skipped changed file {original['folder']}/{original['name']}: an admin override" in output
    assert "Use folder rule instead" in output
    assert "Loaded 0, skipped 17, replaced 0" in output
    assert store.read_bytes(original["id"]) == before
    assert_archive_unmapped()
