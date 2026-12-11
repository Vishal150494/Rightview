import logging

import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from rightview.embeddings import EmbeddingError
from rightview.server import create_app
from test_access import SETTINGS
from test_my import loaded
from test_search_api import sign_in


def before_frontend_fallback(app):
    # create_app ends with the SPA catch-all route; test routes added later must come first.
    app.router.routes.insert(0, app.router.routes.pop())


def assert_safe_error(caplog, route, marker):
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert [record.getMessage() for record in errors] == [f"ValueError {route}"]
    assert not errors[0].exc_info and marker not in caplog.text


def test_asgi_error_before_response(loaded, caplog):
    app = create_app(loaded, SETTINGS)
    route = "/test/failure/{item}"
    marker = "before-response-exception-marker"

    @app.get(route)
    def fail(item: str):
        raise ValueError(marker)

    before_frontend_fallback(app)
    with TestClient(app, raise_server_exceptions=True) as client, caplog.at_level(logging.DEBUG):
        response = client.get("/test/failure/specific-item?private=query")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal error"}
    assert_safe_error(caplog, route, marker)


@pytest.mark.parametrize("async_stream", [False, True], ids=["sync", "async"])
def test_asgi_error_after_first_event(loaded, caplog, async_stream):
    app = create_app(loaded, SETTINGS)
    route = "/test/stream/{item}"
    event = 'event: delta\ndata: {"text":"first event"}\n\n'
    marker = "after-first-event-exception-marker"

    def sync_events():
        yield event
        raise ValueError(marker)

    async def async_events():
        yield event
        raise ValueError(marker)

    @app.get(route)
    def stream(item: str):
        events = async_events() if async_stream else sync_events()
        return StreamingResponse(events, media_type="text/event-stream")

    before_frontend_fallback(app)
    with TestClient(app, raise_server_exceptions=True) as client, caplog.at_level(logging.DEBUG):
        response = client.get("/test/stream/specific-item?private=query")
    assert response.status_code == 200 and response.text == event
    assert_safe_error(caplog, route, marker)


def test_handled_http_and_validation_errors(loaded, monkeypatch, caplog):
    app = create_app(loaded, SETTINGS)
    question = "handled-error-question-marker"
    private_error = "handled-embedding-exception-marker"
    body = {"question": question}

    def unavailable(query):
        raise EmbeddingError(private_error)

    with TestClient(app, raise_server_exceptions=True) as client, caplog.at_level(logging.DEBUG):
        caplog.clear()
        response = client.post("/api/search", json=body)
        assert (response.status_code, response.json()) == (401, {"detail": "Login required"})
        sign_in(client, "rohan")
        response = client.post("/api/search", json=body, headers={"X-CSRF-Token": ""})
        assert (response.status_code, response.json()) == (403, {"detail": "Invalid CSRF token"})
        response = client.post("/api/search", json={**body, "extra": True})
        assert (response.status_code, response.json()) == (422, {"detail": "Invalid request"})
        monkeypatch.setattr(loaded, "embed_query", unavailable)
        response = client.post("/api/search", json=body)
        assert (response.status_code, response.json()) == (503, {"detail": "Search is unavailable"})
    assert not [record for record in caplog.records if record.name == "rightview.server"
                or record.levelno >= logging.WARNING]
    assert question not in caplog.text and private_error not in caplog.text
