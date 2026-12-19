import logging
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from functools import partial
from pathlib import Path

import lancedb
import pytest
from fastapi.testclient import TestClient

from rightview import __main__, accounts, index, pipeline, server, store
from rightview.embeddings import EmbeddingError, FakeEmbedder
from rightview.instance import InstanceBusy, instance_lock
from rightview.models import FakeModel, quote_first
from scripts import setup_demo
from test_access import SETTINGS
from test_documents import text_pdf
from test_reconcile import assert_complete
from test_search_api import sign_in
from test_store import audit_rows


@pytest.fixture
def project(credentials, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(setup_demo.ROOT))
    monkeypatch.setenv("RIGHTVIEW_EMBEDDER", "fake")
    rules = tmp_path / "config" / "folder_rules.yaml"
    rules.parent.mkdir()
    rules.write_bytes(SETTINGS.read_bytes())
    return store.data_dir()


def failed_start(expected):
    result = subprocess.run([sys.executable, "-m", "rightview"], capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 1 and not result.stdout
    assert len(result.stderr.splitlines()) == 1
    assert result.stderr.startswith("Rightview did not start: ")
    assert expected in result.stderr
    for value in ("Traceback", str(Path.cwd()), str(setup_demo.ROOT),
                  os.environ["RIGHTVIEW_DEMO_PASSWORD"], os.environ["RIGHTVIEW_SESSION_SECRET"]):
        assert value not in result.stderr
    return result.stderr


def test_missing_accounts_and_corrupt_accounts(project):
    failed_start("No user accounts")
    (project / "accounts.sqlite3").write_bytes(b"invalid database")
    assert "backup" in failed_start("Invalid accounts database")


@pytest.fixture
def accounts_only(project):
    rules = Path("config/folder_rules.yaml")
    rules.write_text("Policies: {read: [everyone]}\n", encoding="utf-8")
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan")
    assert not (project / "catalog.sqlite3").exists()
    return rules


def test_accounts_only_startup_creates_catalog_and_audits_refusal(project, accounts_only):
    model = FakeModel(quote_first)
    app = server.create_app(FakeEmbedder(), accounts_only, model)
    with TestClient(app) as client:
        assert (project / "catalog.sqlite3").is_file()
        assert store.all_files() == [] and audit_rows(project) == []
        sign_in(client, "rohan")
        response = client.post("/api/ask", json={"question": "Is there a leave policy?"})
    assert response.status_code == 200 and response.json()["refused"]
    row, = audit_rows(project)
    assert (row["action"], row["username"], row["outcome"]) == ("question", "rohan", "refused")
    assert row["scope_file_count"] == 0 and row["sent_files"] == "[]"
    assert not model.calls


@pytest.mark.parametrize("remains", ["files", "index"])
def test_accounts_only_startup_refuses_to_recreate_lost_catalog(project, accounts_only, remains):
    directory = project / remains
    directory.mkdir()
    if remains == "files":
        (directory / "stored").write_bytes(b"stored fixture")
    app = server.create_app(FakeEmbedder(), accounts_only)
    with pytest.raises(store.StoreError, match="^Missing Rightview catalog$"), TestClient(app):
        pytest.fail("Server started")
    assert "Restore data/ from a backup" in failed_start("Missing Rightview catalog")
    assert not (project / "catalog.sqlite3").exists()


def test_busy_missing_and_corrupt_catalog(project):
    setup_demo.setup(FakeEmbedder())
    with instance_lock(project):
        failed_start("Another Rightview process is using this data folder")
    catalog = project / "catalog.sqlite3"
    catalog.unlink()
    assert "backup" in failed_start("Missing Rightview catalog")
    catalog.write_bytes(b"invalid database")
    assert "backup" in failed_start("Invalid Rightview catalog")
    with pytest.raises(store.StoreError, match="Invalid Rightview catalog"):
        store.ready_files()


def test_locked_databases(project, monkeypatch):
    setup_demo.setup(FakeEmbedder())
    monkeypatch.setattr(sqlite3, "connect", partial(sqlite3.connect, timeout=0.05))
    with closing(sqlite3.connect(project / "catalog.sqlite3")) as db:
        db.execute("BEGIN EXCLUSIVE")
        with pytest.raises(store.StoreError, match="^Catalog could not be opened$"):
            store.ready_files()
        assert "Don't restore from a backup" in failed_start("Catalog could not be opened")
    with closing(sqlite3.connect(project / "accounts.sqlite3")) as db:
        db.execute("BEGIN EXCLUSIVE")
        with pytest.raises(accounts.AccountsError, match="^Accounts database could not be opened$"):
            accounts.all_users()
        assert "Don't restore from a backup" in failed_start("Accounts database could not be opened")


def test_access_filter_preserves_unexpected_arguments():
    args = ("client", "POST", "/api/ask", 200)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s", args, None)
    assert __main__._path_only(record) is True
    assert record.args == args


def test_dimension_mismatch(project):
    embedder = FakeEmbedder()
    embedder.dimension = 768
    setup_demo.setup(embedder)
    assert "rebuild" in failed_start("different embedding size").lower()


def test_startup_rebuilds_legacy_index(project, accounts_only):
    accounts_only.write_text("Policies: {read: [everyone], add: [user:rohan]}\n", encoding="utf-8")
    access_users = accounts.all_users()
    server.access.load_rules(accounts_only, access_users)
    embedder = FakeEmbedder()
    ids = [pipeline.add("rohan", "Policies", name, text_pdf([body]), embedder)
           for name, body in [("a.pdf", "first"), ("b.pdf", "second")]]
    db = lancedb.connect(project / "index")
    db.open_table("chunks").drop_columns(["label_hash"])
    query = embedder.embed_query("first")
    assert index.search(query, ids, 5) == []
    app = server.create_app(embedder, accounts_only)
    with TestClient(app):
        assert app.state.reconcile_report["counts"]["rebuilt"] == 2
        assert_complete(project)
        assert {hit["file_id"] for hit in index.search(query, ids, 5)} == set(ids)


def test_bad_rules_do_not_echo_yaml(project):
    setup_demo.setup(FakeEmbedder())
    Path("config/folder_rules.yaml").write_text("private input: [", encoding="utf-8")
    assert "private input" not in failed_start("folder_rules.yaml")


def test_main_holds_lock_and_runs_checks_once(project, monkeypatch, caplog):
    setup_demo.setup(FakeEmbedder())
    original = server.reconcile
    calls = []

    def reconcile(embedder):
        calls.append(1)
        return original(embedder)

    def serve(uvicorn_server):
        with pytest.raises(InstanceBusy), instance_lock(project):
            pytest.fail("Instance lock released before serving")
        assert uvicorn_server.config.lifespan == "off"
        assert uvicorn_server.config.access_log
        for name in ("httpx", "httpcore", "ollama"):
            assert logging.getLogger(name).level == logging.WARNING
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s",
                                   ("client", "POST", "/api/ask?private", "1.1", 200), None)
        assert logging.getLogger("uvicorn.access").filter(record)
        assert record.args[2] == "/api/ask"
        # pypdf can include the first bytes of malformed documents in warnings.
        with caplog.at_level(logging.DEBUG):
            pipeline.add("meera", "Policies", "broken.pdf", b"QZ917 invalid PDF", FakeEmbedder())
        assert "QZ917" not in caplog.text
        uvicorn_server.started = True

    monkeypatch.setattr(server, "reconcile", reconcile)
    monkeypatch.setattr(__main__._Server, "run", serve)
    __main__.main()
    assert calls == [1]
    with instance_lock(project):
        pass


def test_embedding_failure_and_unexpected_bug(project, monkeypatch, capsys):
    setup_demo.setup(FakeEmbedder())

    def fail(embedder):
        raise EmbeddingError("private model input")

    monkeypatch.setattr(server, "reconcile", fail)
    with pytest.raises(SystemExit) as error:
        __main__.main()
    assert error.value.code == 1
    message = capsys.readouterr().err
    assert len(message.splitlines()) == 1 and "nomic-embed-text" in message
    assert "private model input" not in message

    def bug(embedder):
        raise RuntimeError("private bug detail")

    monkeypatch.setattr(server, "reconcile", bug)
    with pytest.raises(SystemExit) as error:
        __main__.main()
    assert error.value.code == 1
    message = capsys.readouterr().err
    assert "Traceback" in message and "RuntimeError" in message
    assert "private bug detail" not in message
