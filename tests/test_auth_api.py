import json
import os
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from rightview import accounts, server
from rightview.embeddings import FakeEmbedder


@pytest.fixture
def app(credentials, tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_text("{}", encoding="utf-8")
    return server.create_app(FakeEmbedder(), rules)


@pytest.fixture
def client(app, credentials):
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan")
    with TestClient(app) as client:
        yield client


def login(client, username="rohan", *, wrong=False, **kwargs):
    return client.post("/api/login", json={
        "username": username,
        "password": secrets.token_urlsafe() if wrong else os.environ["RIGHTVIEW_DEMO_PASSWORD"],
    }, **kwargs)


def test_login_identity_csrf_and_replay(client, credentials):
    assert client.get("/api/me").status_code == 401
    response = login(client, headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"username", "roles", "csrf_token"}
    assert body["username"] == "rohan" and body["roles"] == ["Employee"]
    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "samesite=strict", "path=/"))
    saved = client.cookies["rv_session"]
    matches = client.get("/api/me?username=admin", headers={"username": "admin"}).json() == body
    assert matches, "Session identity changed"
    assert client.post("/api/logout").status_code == 403
    assert client.post("/api/logout", headers={"X-CSRF-Token": secrets.token_urlsafe()}).status_code == 403
    assert client.post("/api/logout", headers={"X-CSRF-Token": body["csrf_token"]}).status_code == 200
    assert "rv_session" not in client.cookies
    client.cookies.set("rv_session", saved)
    assert client.get("/api/me").status_code == 401


def test_tampering_and_expiry(client, credentials, monkeypatch):
    monkeypatch.setattr(accounts, "time", lambda: 100)
    login(client)
    saved = client.cookies["rv_session"]
    client.cookies.clear()
    client.cookies.set("rv_session", "x" + saved)
    assert client.get("/api/me").status_code == 401
    client.cookies.set("rv_session", saved)
    monkeypatch.setattr(accounts, "time", lambda: 100 + 43200)
    assert client.get("/api/me").status_code == 401


def test_failed_login_and_lockout(client, credentials, monkeypatch):
    monkeypatch.setattr(server, "monotonic", lambda: 100)
    with patch.object(accounts.bcrypt, "checkpw", wraps=accounts.bcrypt.checkpw) as check:
        unknown = login(client, "unknown", wrong=True)
        assert check.call_count == 1
        rejected = client.post("/api/login", json={
            "username": "unknown", "password": secrets.token_hex(2),
        }).status_code == 401
        assert rejected and check.call_count == 2
    failed = login(client, wrong=True)
    assert failed.status_code == unknown.status_code == 401
    assert failed.json() == unknown.json()
    for _ in range(4):
        assert login(client, wrong=True).status_code == 401
    assert login(client).status_code == 429
    monkeypatch.setattr(server, "monotonic", lambda: 160)
    assert login(client).status_code == 200


def test_login_input(client, credentials):
    rejected = client.post("/api/login", data=dict(
        username="rohan", password=os.environ["RIGHTVIEW_DEMO_PASSWORD"]
    )).status_code >= 400
    assert rejected, "Form login accepted"
    assert login(client, headers={"Origin": "http://foreign.invalid"}).status_code == 403
    invalid = client.post("/api/login", json={"password": os.environ["RIGHTVIEW_DEMO_PASSWORD"]})
    assert invalid.status_code == 422
    exposed = os.environ["RIGHTVIEW_DEMO_PASSWORD"] in invalid.text
    assert not exposed, "Validation response exposed the password"


def test_identity_schema(client):
    schema = client.get("/openapi.json").json()

    def expand(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return expand(schema["components"]["schemas"][node["$ref"].split("/")[-1]])
            return {k: expand(v) for k, v in node.items()}
        if isinstance(node, list):
            return [expand(v) for v in node]
        return node

    # D32: only login takes a username. The admin audit filter and the admin user routes (D83)
    # are the exceptions: they name another account and never identify the caller.
    filters = {("/api/admin/audit", "get", "username")}
    targets = {"/api/admin/users", "/api/admin/users/{username}", "/api/admin/users/{username}/password"}
    for path, methods in schema["paths"].items():
        if path in targets:
            continue
        for method, operation in methods.items():
            parameters = [p for p in operation.get("parameters") or []
                          if (path, method, p["name"]) not in filters or p["in"] != "query"]
            inputs = expand([parameters, operation.get("requestBody")])
            assert ("username" in json.dumps(inputs).lower()) == (path == "/api/login"), (path, method)


@pytest.mark.parametrize("missing", [True, False])
def test_secret_required(app, monkeypatch, missing):
    if missing:
        monkeypatch.delenv("RIGHTVIEW_SESSION_SECRET")
    else:
        monkeypatch.setenv("RIGHTVIEW_SESSION_SECRET", secrets.token_urlsafe()[:31])
    with pytest.raises(ValueError, match="RIGHTVIEW_SESSION_SECRET"), TestClient(app):
        pytest.fail("Server started")


def test_command_missing_secret(credentials, tmp_path, monkeypatch):
    monkeypatch.delenv("RIGHTVIEW_SESSION_SECRET")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    result = subprocess.run([sys.executable, "-m", "rightview"], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "RIGHTVIEW_SESSION_SECRET" in result.stderr
    assert ".env" in result.stderr and "project folder" in result.stderr


def test_command_failed_startup_without_env_file(credentials, tmp_path, monkeypatch):
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("RIGHTVIEW_EMBEDDER", "fake")
    result = subprocess.run([sys.executable, "-m", "rightview"], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "folder_rules.yaml" in result.stderr
    assert ".env" in result.stderr and "project folder" in result.stderr


def test_empty_accounts_explain_setup(app):
    with pytest.raises(ValueError) as error, TestClient(app):
        pytest.fail("Server started")
    assert str(error.value) == "No user accounts. For the demo, run python -m scripts.setup_demo first."


def test_stale_failures_are_pruned(client, monkeypatch):
    monkeypatch.setattr(server, "monotonic", lambda: 100)
    for _ in range(4):
        assert login(client, wrong=True).status_code == 401
    monkeypatch.setattr(server, "monotonic", lambda: 1001)
    assert login(client, "unknown", wrong=True).status_code == 401
    assert "rohan" not in client.app.state.failures
    assert login(client, wrong=True).status_code == 401
    assert login(client).status_code == 200


def test_login_checks_can_overlap(client, monkeypatch):
    barrier = Barrier(2)
    original = accounts.verified_password_hash

    def check(username, password):
        barrier.wait(timeout=5)
        return original(username, password)

    monkeypatch.setattr(accounts, "verified_password_hash", check)
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(login, client, user, wrong=True) for user in ("rohan", "meera")]
        assert [call.result(timeout=10).status_code for call in calls] == [401, 401]


def test_startup_disables_auto_telemetry_and_cleans_sessions(credentials, tmp_path, monkeypatch):
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    rules = tmp_path / "rules.yaml"
    rules.write_text("{}", encoding="utf-8")
    app = server.create_app(FakeEmbedder(), rules)
    assert app._telemetry["auto_configure"] is False
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan")
    monkeypatch.setattr(accounts, "time", lambda: 100)
    checked = accounts.verified_password_hash("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"])
    cookie, _ = accounts.create_session("rohan", checked)
    monkeypatch.setattr(accounts, "time", lambda: 43300)
    with TestClient(app):
        monkeypatch.setattr(accounts, "time", lambda: 100)
        assert accounts.get_session(cookie) is None
