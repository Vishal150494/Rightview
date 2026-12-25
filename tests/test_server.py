import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from rightview import access, index, pipeline, search, store
from rightview.embeddings import FakeEmbedder
from rightview.instance import InstanceBusy
from rightview.lock import shared_lock
from rightview.server import create_app
from rightview.settings import load_settings
from scripts import setup_demo
from test_documents import text_pdf
from test_reconcile import disk
from test_store import root


RULES = setup_demo.ROOT / "config" / "folder_rules.yaml"
BUSY = "Another Rightview process is using this data folder"


@pytest.fixture
def demo(root, monkeypatch, tmp_path, credentials):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RIGHTVIEW_EMBEDDER", "fake")
    # setup() rather than main(): main() turns any error into argparse's SystemExit, and a
    # SystemExit raised in a fixture leaves pytest's fixture state broken, so every later test on
    # the same xdist worker errors at setup (the Dec 22 cascade of 21 errors).
    setup_demo.setup(FakeEmbedder())
    return create_app(FakeEmbedder(), RULES, static_dir=tmp_path / "unbuilt")


def test_startup_and_routes(demo, root):
    orphan = root / "files" / "orphan.tmp"
    orphan.write_bytes(b"orphan")
    with TestClient(demo) as client:
        assert not orphan.exists()
        assert demo.state.reconcile_report["counts"]["removed_files"] == 1
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        paths = {"/api/health", "/api/login", "/api/logout", "/api/me", "/api/search", "/api/ask", "/api/ask/stream"}
        paths.update({"/api/history", "/api/history/{entry_id}"})
        paths.update({"/api/upload/folders", "/api/upload/audience", "/api/folders", "/api/files", "/api/files/search",
                      "/api/files/{file_id}/replace", "/api/files/{file_id}", "/api/files/{file_id}/move",
                      "/api/upload/people", "/api/upload/folder-access", "/api/folders/{folder}"})
        paths.update({"/api/admin/status", "/api/admin/access-map",
                      "/api/admin/files/{file_id}/override", "/api/admin/files/{file_id}",
                      "/api/admin/rules/reload", "/api/admin/audit", "/api/admin/audit/clear", "/api/admin/audit/export",
                      "/api/admin/leak-check", "/api/admin/leak-check/cancel", "/api/admin/access-test", "/api/admin/users",
                      "/api/admin/users/{username}", "/api/admin/users/{username}/password", "/api/me/password",
                      "/api/me/access-map"})
        assert {route.path for route in demo.routes} == paths | {"/api/folders/{folder:path}",
            "/openapi.json", "/api/{path:path}", "/assets/{file_path:path}", "/{path:path}",
        }
        assert set(client.get("/openapi.json").json()["paths"]) == paths
        for path in ("/docs", "/redoc"):
            assert client.get(path).status_code == 404


@pytest.mark.parametrize("missing", [True, False])
def test_bad_catalog_stops_before_serving_or_removing_files(demo, root, missing):
    catalog = root / "catalog.sqlite3"
    if missing:
        catalog.unlink()
    else:
        catalog.write_bytes(b"corrupt")
    before = disk(root / "files")
    assert before
    with pytest.raises(store.StoreError):
        with TestClient(demo):
            pytest.fail("Server accepted requests")
    assert disk(root / "files") == before


def test_dimension_mismatch_leaves_index_untouched(demo, root):
    before = disk(root / "index")
    app = create_app(SimpleNamespace(dimension=768), RULES)
    with pytest.raises(index.DimensionMismatch), TestClient(app):
        pytest.fail("Server accepted requests")
    assert disk(root / "index") == before
    with TestClient(demo) as client:
        assert client.get("/api/health").status_code == 200


def test_invalid_rules_stop_startup(demo, tmp_path):
    rules = tmp_path / "folder_rules.yaml"
    rules.write_text("Policies: [", encoding="utf-8")
    app = create_app(FakeEmbedder(), rules)
    with pytest.raises(access.SettingsError), TestClient(app):
        pytest.fail("Server accepted requests")


def test_exclusive_until_shutdown(demo):
    other = create_app(FakeEmbedder(), RULES)
    with TestClient(demo):
        with pytest.raises(InstanceBusy, match=BUSY), TestClient(other):
            pytest.fail("Second server started")
    with TestClient(other) as client:
        assert client.get("/api/health").status_code == 200


def test_demo_process_refuses_running_store(demo):
    with TestClient(demo):
        result = subprocess.run(
            [sys.executable, "-m", "scripts.setup_demo", "--embedder", "fake"],
            cwd=setup_demo.ROOT, capture_output=True, text=True, timeout=30,
        )
    assert result.returncode != 0
    assert BUSY in result.stderr


def test_direct_demo_setup_refuses_running_store(demo):
    with TestClient(demo), pytest.raises(InstanceBusy, match=BUSY):
        setup_demo.setup(FakeEmbedder())


@pytest.mark.parametrize("operation", ["search", "add"])
def test_shared_lock_blocks_until_released(demo, operation):
    started = Event()
    data = text_pdf(["new policy"])

    def run():
        started.set()
        if operation == "search":
            return search.search("rohan", "leave", FakeEmbedder())
        return pipeline.add("meera", "Policies", "new.pdf", data, FakeEmbedder())

    with ThreadPoolExecutor(max_workers=1) as pool:
        with shared_lock:
            future = pool.submit(run)
            assert started.wait(1)
            with pytest.raises(TimeoutError):
                future.result(timeout=0.15)
        assert future.result(timeout=10)


@patch.dict(os.environ)
def test_settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    os.environ.pop("RIGHTVIEW_DATA_DIR", None)
    os.environ.pop("RIGHTVIEW_EMBEDDER", None)
    os.environ.pop("RIGHTVIEW_MAX_UPLOAD_MB", None)
    os.environ.pop("RIGHTVIEW_MODEL", None)
    os.environ.pop("RIGHTVIEW_EXCERPTS", None)
    assert load_settings() == (Path("data"), "ollama", 25 * 1024 * 1024, "qwen2.5:7b", 3)
    (tmp_path / ".env").write_text(
        "RIGHTVIEW_DATA_DIR=local\nRIGHTVIEW_EMBEDDER=fake\nRIGHTVIEW_MAX_UPLOAD_MB=2\n", encoding="utf-8"
    )
    os.environ["RIGHTVIEW_DATA_DIR"] = "external"
    assert load_settings() == (Path("external"), "fake", 2 * 1024 * 1024, "qwen2.5:7b", 3)
    os.environ["RIGHTVIEW_EMBEDDER"] = ""
    assert load_settings().embedder == "ollama"
    for value, expected in [("", "qwen2.5:7b"), ("model:latest", "model:latest")]:
        os.environ["RIGHTVIEW_MODEL"] = value
        assert load_settings().model == expected
    for value in ("bad name", "bad\nname", "x" * 101):
        os.environ["RIGHTVIEW_MODEL"] = value
        with pytest.raises(ValueError, match="RIGHTVIEW_MODEL must be an Ollama model name"):
            load_settings()
    os.environ.pop("RIGHTVIEW_MODEL")
    assert store.data_dir() == Path("external")
    for invalid in ("0", "1.5", "large"):
        os.environ["RIGHTVIEW_MAX_UPLOAD_MB"] = invalid
        with pytest.raises(ValueError, match="RIGHTVIEW_MAX_UPLOAD_MB"):
            load_settings()
    os.environ["RIGHTVIEW_EMBEDDER"] = "unknown"
    with pytest.raises(ValueError, match="RIGHTVIEW_EMBEDDER"):
        load_settings()


@pytest.mark.parametrize("value, expected", [("", 3), ("1", 1), ("3", 3), ("5", 5),
                                            ("0", None), ("6", None), ("abc", None), ("2.5", None)])
def test_excerpt_setting(tmp_path, monkeypatch, value, expected):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RIGHTVIEW_EXCERPTS", value)
    if expected is None:
        # ValueError, not access.SettingsError: test_access.py reloads access, which makes a new
        # SettingsError class while settings.py keeps the old one (order-dependent under xdist).
        with pytest.raises(ValueError, match="^RIGHTVIEW_EXCERPTS must be a whole number from 1 to 5$"):
            load_settings()
    else:
        assert load_settings().excerpts == expected
