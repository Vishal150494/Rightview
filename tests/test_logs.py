import logging
import os

from fastapi.testclient import TestClient

from rightview import answers
from rightview.models import FakeModel
from rightview.server import create_app
from test_access import SETTINGS
from test_my import loaded
from test_search_api import sign_in


def test_route_failure_is_handled_before_uvicorn(loaded, monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise RuntimeError("private exception detail")

    monkeypatch.setattr(answers, "answer", fail)
    with TestClient(create_app(loaded, SETTINGS, FakeModel(None))) as client:
        sign_in(client, "rohan")
        with caplog.at_level(logging.DEBUG):
            response = client.post("/api/ask", json={"question": "private question"})
    assert response.status_code == 500 and response.json() == {"detail": "Internal error"}
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in errors] == ["RuntimeError /api/ask"]
    assert not errors[0].exc_info and "private" not in caplog.text


def test_flow_and_startup_logs(loaded, monkeypatch, caplog):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    replies = iter([{"answer": "private answer", "sources": [1]},
                    {"answer": answers.REFUSAL, "sources": []}])
    model = FakeModel(lambda messages: next(replies))
    question = "private question about leave"
    sensitive = [question, "private answer", answers.REFUSAL, "FICTIONAL TEST DOCUMENT",
                 os.environ["RIGHTVIEW_DEMO_PASSWORD"], os.environ["RIGHTVIEW_SESSION_SECRET"]]
    for name in ("rightview", "httpx", "httpcore", "ollama"):
        caplog.set_level(logging.DEBUG, logger=name)
    with caplog.at_level(logging.DEBUG), TestClient(create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "rohan")
        cookie = client.cookies["rv_session"]
        sensitive.extend([cookie, cookie.split(".")[0], client.get("/api/me").json()["csrf_token"]])
        body = {"question": question}
        search = client.post("/api/search", json=body)
        assert not search.request.url.query
        sensitive.extend(hit["text"] for hit in search.json()["results"])
        for refused in (False, True):
            response = client.post("/api/ask", json=body)
            assert not response.request.url.query and response.json()["refused"] is refused
        assert client.post("/api/logout").status_code == 200
        sign_in(client, "admin")
        sensitive.extend([client.cookies["rv_session"], client.headers["X-CSRF-Token"]])
        assert client.get("/api/admin/status").status_code == 200
    sensitive.extend(m["content"] for call in model.calls for m in call)
    assert not any(value in caplog.text for value in sensitive)
    summaries = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Rightview ready")]
    assert summaries == ["Rightview ready: 17 ready, 0 problems"]
