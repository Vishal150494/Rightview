import logging
from pathlib import Path
from urllib.parse import unquote

import pytest
from anyio import run
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Route

from rightview import access, answers
from rightview.embeddings import FakeEmbedder
from rightview.models import FakeModel
from rightview.server import SecurityHeadersMiddleware, create_app
from test_my import loaded
from test_search_api import sign_in


RULES = Path(__file__).resolve().parents[1] / "config" / "folder_rules.yaml"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")
SECURITY = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
}


@pytest.fixture
def static_dir(tmp_path):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<h1>Rightview</h1>", encoding="utf-8")
    (folder / "favicon.svg").write_text("<svg></svg>", encoding="utf-8")
    (folder / "assets" / "app.js").write_text("console.log('ready')", encoding="utf-8")
    return folder


@pytest.fixture
def client(static_dir):
    return TestClient(create_app(FakeEmbedder(), RULES, static_dir=static_dir))


def test_assets_direct_files_and_spa_fallback(client):
    for method in ("get", "head"):
        asset = getattr(client, method)("/assets/app.js")
        assert asset.status_code == 200
        assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert asset.content == (b"console.log('ready')" if method == "get" else b"")

        direct = getattr(client, method)("/favicon.svg")
        assert direct.status_code == 200
        assert direct.headers["cache-control"] == "no-cache"
        assert direct.content == (b"<svg></svg>" if method == "get" else b"")

        for path in ("/", "/chat/earlier-question"):
            page = getattr(client, method)(path)
            assert page.status_code == 200
            assert page.headers["cache-control"] == "no-store"
            assert page.content == (b"<h1>Rightview</h1>" if method == "get" else b"")


def test_api_and_non_get_never_fall_back_to_html(client):
    for method in ("get", "post"):
        unknown = getattr(client, method)("/api/no-such-route")
        assert unknown.status_code == 404 and unknown.json() == {"detail": "Not Found"}
    assert client.get("/assets/missing.js").status_code == 404
    for path in ("/", "/chat/earlier-question"):
        response = client.post(path)
        assert response.status_code in (404, 405)
        assert "<h1>Rightview</h1>" not in response.text
    paths = client.get("/openapi.json").json()["paths"]
    assert "/assets/{file_path}" not in paths and "/{path}" not in paths


@pytest.mark.parametrize("path", [
    "/assets/../outside.txt", "/assets/%2e%2e%2foutside.txt",
    "/assets/..%5coutside.txt", "/assets/%2foutside.txt",
    "/assets/C:%5cWindows%5coutside.txt",
    "/assets/.hidden", "/chat/.hidden",
])
def test_unsafe_paths_are_404(client, path):
    # HTTP clients normalize literal ../ before sending it, so send the raw ASGI path.
    async def request_raw():
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "scheme": "http", "path": unquote(path),
            "raw_path": path.encode("ascii"), "root_path": "", "query_string": b"",
            "headers": [(b"host", b"testserver")],
            "client": ("testclient", 123), "server": ("testserver", 80),
        }
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await client.app(scope, receive, send)
        return messages[0]["status"]

    assert run(request_raw) == 404


def test_symlink_outside_static_dir_is_404(client, static_dir, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    link = static_dir / "assets" / "outside.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks are unavailable on this host")
    assert client.get("/assets/outside.txt").status_code == 404


def test_missing_index_keeps_api_and_logs_once(loaded, tmp_path, caplog):
    app = create_app(loaded, RULES, static_dir=tmp_path / "unbuilt")
    with caplog.at_level(logging.INFO, logger="rightview.server"), TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        response = client.get("/")
        assert response.status_code == 404
        assert response.json() == {"detail": "Frontend not built"}
    assert [record.message for record in caplog.records if "Frontend not built" in record.message] == [
        "Frontend not built",
    ]


@pytest.mark.parametrize("location", ["same", "inside"])
def test_startup_rejects_data_inside_static_dir(tmp_path, monkeypatch, location):
    monkeypatch.chdir(tmp_path)
    static_dir = tmp_path / "dist"
    data_dir = static_dir if location == "same" else static_dir / "data"
    monkeypatch.setenv("RIGHTVIEW_DATA_DIR", str(data_dir))
    app = create_app(FakeEmbedder(), RULES, static_dir=static_dir)
    with pytest.raises(access.SettingsError) as caught, TestClient(app):
        pytest.fail("Server started with data inside public files")
    assert str(static_dir) not in str(caught.value)
    assert str(data_dir) not in str(caught.value)


def test_security_headers_and_existing_route_headers(client):
    for path in ("/", "/api/health", "/api/missing"):
        response = client.get(path)
        assert all(response.headers[name] == value for name, value in SECURITY.items())
        assert response.headers.get("content-security-policy") == (CSP if path == "/" else None)

    async def custom(request):
        return HTMLResponse("<p>custom</p>", headers={
            "X-Frame-Options": "SAMEORIGIN", "Content-Security-Policy": "default-src 'none'",
        })

    wrapped = Starlette(routes=[Route("/", custom)])
    wrapped.add_middleware(SecurityHeadersMiddleware)
    response = TestClient(wrapped).get("/")
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["content-security-policy"] == "default-src 'none'"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_stream_still_sends_delta_before_final(loaded, tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    model = FakeModel(lambda _: {"answer": "Policy answer", "sources": [1]}, fragment_size=1)
    app = create_app(loaded, RULES, model, static_dir=tmp_path / "dist")
    with TestClient(app) as client:
        sign_in(client, "rohan")
        response = client.post("/api/ask/stream", json={"question": "What is the leave policy?"})
    assert response.status_code == 200
    assert response.text.index("event: delta") < response.text.index("event: final")
    assert response.headers["content-type"].startswith("text/event-stream")
    assert all(response.headers[name] == value for name, value in SECURITY.items())
    assert "content-security-policy" not in response.headers
