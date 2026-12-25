import asyncio
import json
import logging
import re
from contextlib import aclosing
from unittest.mock import Mock

import pytest
from anyio import fail_after, sleep_forever, to_thread
from fastapi.testclient import TestClient

from rightview import answers, pipeline, search, server
from rightview.embeddings import EmbeddingError
from rightview.models import MODEL_FAILURE, FakeModel, ModelError, quote_first
from scripts.score_questions import QUESTIONS
from test_access import SETTINGS
from test_answers import OVERTIME_EXCERPTS
from test_documents import text_pdf
from test_my import loaded
from test_question_audit import reject_audit, rows
from test_search_api import sign_in


PATH = "/api/ask/stream"
QUESTION = "my leave details: private-question-marker"
ANSWER = 'Private-answer-marker\n"Line two"'
REPLY = {"answer": ANSWER, "sources": [1]}
REFUSAL = {"answer": answers.REFUSAL, "refused": True, "sources": []}


@pytest.fixture(autouse=True)
def private_logs(caplog):
    with caplog.at_level(logging.DEBUG):
        yield
    assert all(text not in caplog.text for text in [QUESTION, ANSWER, "Private-answer-marker",
                                                  *(q for _, q in QUESTIONS)])


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    return FakeModel(lambda _: REPLY, fragment_size=1)


@pytest.fixture
def client(loaded, model):
    with TestClient(server.create_app(loaded, SETTINGS, model)) as client:
        yield client


def post(client, question=QUESTION):
    return client.post(PATH, json={"question": question})


def events(response):
    assert response.status_code == 200
    assert response.text.endswith("\n\n")
    result = []
    for event in response.text[:-2].split("\n\n"):
        name, data = event.split("\n")
        assert name.startswith("event: ") and data.startswith("data: ")
        result.append((name[7:], json.loads(data[6:])))
    assert result.pop(0) == ("started", {})
    assert all(name == "delta" for name, _ in result[:-1])
    assert result[-1][0] in {"final", "error"}
    return result


def test_route_contract(client):
    assert post(client).status_code == 401
    sign_in(client, "rohan")
    assert client.post(PATH, json={"question": QUESTION},
                       headers={"X-CSRF-Token": ""}).status_code == 403
    for invalid in ({"question": ""}, {"question": "x" * 501}, {"question": QUESTION, "extra": 1}):
        response = client.post(PATH, json=invalid)
        assert response.status_code == 422 and response.json() == {"detail": "Invalid request"}
    assert rows() == []
    assert events(post(client, "x" * 500))[-1][0] == "final"
    row, = rows()
    assert row["question"] == "x" * 500


def test_headers_and_framing(client, model):
    sign_in(client, "rohan")
    model.fragment_size = 400
    response = post(client)
    assert response.headers["content-type"].split(";")[0] == "text/event-stream"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    delta, final = events(response)
    assert delta == ("delta", {"text": ANSWER})
    assert final[0] == "final" and final[1]["answer"] == ANSWER


def test_configured_excerpt_limit_for_both_routes(loaded, model, monkeypatch):
    monkeypatch.setenv("RIGHTVIEW_EXCERPTS", "2")
    with TestClient(server.create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "rohan")
        body = {"question": "leave"}
        assert events(post(client, body["question"]))[-1][0] == "final"
        assert client.post("/api/ask", json=body).status_code == 200
        search_result = client.post("/api/search", json=body)
        assert search_result.status_code == 200
        assert len(search_result.json()["results"]) == 5
    assert len(model.calls) == 2
    for messages in model.calls:
        assert re.findall(r"^\[(\d+)\]", messages[1]["content"], re.M) == ["1", "2"]
        assert messages[1]["content"].splitlines()[0] == (
            "Asked by rohan, whose full name is Rohan Mehta. When the question says I, me or my, it means "
            "Rohan Mehta. Their own payslip folder: Rohan. Documents about other people are not about the asker."
        )


def test_final_citation_uses_supporting_page(client, loaded, model, monkeypatch):
    sign_in(client, "rohan")
    question = "What is the night shift allowance?"
    hits, catalog = search.retrieve("rohan", question, loaded.embed_query(question), 1, False, None)
    hit, = hits
    sent = [dict(hit, page=page, text=text) for _, page, text in OVERTIME_EXCERPTS]
    monkeypatch.setattr(search, "retrieve", lambda *args: (sent, catalog))
    reply = {"answer": "The night shift allowance is Rs. 450 per night.", "sources": [2]}
    model.reply = lambda messages: reply

    direct = client.post("/api/ask", json={"question": question})
    assert direct.status_code == 200
    terminal = events(post(client, question))[-1]
    assert terminal == ("final", direct.json())
    assert terminal[1]["sources"] == [{
        "file_id": hit["file_id"], "folder": hit["folder"], "name": hit["name"], "page": 1,
    }]


def test_parity_for_demo_questions(loaded, monkeypatch, caplog):
    # Advance between releases so all the text is sent in deltas in this test.
    monkeypatch.setattr(server.answer_stream, "monotonic", iter(range(10_000)).__next__)
    with TestClient(server.create_app(loaded, SETTINGS, FakeModel(quote_first))) as client:
        for number, (username, question) in enumerate(QUESTIONS, 1):
            sign_in(client, username)
            streamed = events(post(client, question))
            assert len(rows()) == 2 * number - 1
            response = client.post("/api/ask", json={"question": question})
            assert response.status_code == 200
            expected = response.json()
            assert streamed[-1] == ("final", expected)
            if not expected["refused"]:
                assert "".join(event["text"] for _, event in streamed[:-1]) == expected["answer"]
                assert expected["answer"] not in caplog.text
            assert len(rows()) == 2 * number
            actual, sync = rows()[-2:]
            skip = {"id", "occurred_at"}
            assert {k: actual[k] for k in actual.keys() - skip} == {k: sync[k] for k in sync.keys() - skip}


def sent_hits(loaded):
    return search.search("meera", QUESTION, loaded, personal=True, named=None)


@pytest.mark.parametrize("change", ["move", "replace", "delete", "uncited"])
def test_revocation_stops_stream_before_next_delta(client, loaded, model, monkeypatch, change):
    sign_in(client, "meera")
    hits = sent_hits(loaded)
    file_id = hits[0]["file_id"]
    if change == "uncited":
        file_id = next(hit["file_id"] for hit in hits if hit["file_id"] != file_id)
    payload = json.dumps(REPLY)
    first_delta = payload.index(ANSWER[0]) + 1
    monkeypatch.setattr(server.answer_stream, "monotonic", iter(range(10_000)).__next__)

    async def change_file():
        if model.fragments_produced == first_delta:
            if change == "delete":
                await to_thread.run_sync(pipeline.delete, "meera", file_id)
            elif change == "replace":
                await to_thread.run_sync(pipeline.replace, "meera", file_id,
                                         text_pdf(["replacement"]), loaded)
            else:
                await to_thread.run_sync(pipeline.move, "meera", file_id, "HR/Payslips/Rohan", loaded)

    model.before_fragment = change_file
    assert events(post(client)) == [("delta", {"text": ANSWER[0]}), ("final", REFUSAL)]
    assert model.closed and first_delta < model.fragments_produced < len(payload)
    row, = rows()
    assert row["outcome"] == "revoked" and row["cited_files"] == "[]"
    assert file_id in {file["file_id"] for file in json.loads(row["sent_files"])}


def test_revocation_after_last_fragment(client, loaded, model):
    sign_in(client, "meera")
    file_id = sent_hits(loaded)[0]["file_id"]
    original = model.stream

    async def revoke_at_end(messages):
        async with aclosing(original(messages)) as fragments:
            async for fragment in fragments:
                yield fragment
        await to_thread.run_sync(pipeline.move, "meera", file_id, "HR/Payslips/Rohan", loaded)

    model.stream = revoke_at_end
    assert events(post(client))[-1] == ("final", REFUSAL)
    row, = rows()
    assert row["outcome"] == "revoked" and row["cited_files"] == "[]"
    assert model.closed and model.fragments_produced == len(json.dumps(REPLY))


def test_delta_pacing_and_checks(client, model, monkeypatch):
    sign_in(client, "rohan")
    clock = 0.0
    checked = []
    original = answers._recheck

    async def tick():
        nonlocal clock
        clock = min(clock + 0.125, 2.5)

    def recheck(*args, **kwargs):
        checked.append(clock)
        return original(*args, **kwargs)

    model.before_fragment = tick
    monkeypatch.setattr(server.answer_stream, "monotonic", lambda: clock)
    monkeypatch.setattr(answers, "_recheck", recheck)
    emitted = events(post(client))
    deltas = emitted[:-1]
    assert len(deltas) > 1 and len(checked) == len(deltas) + 1
    assert all(b - a >= 0.5 for a, b in zip(checked[:-2], checked[1:-1]))
    assert checked[-1] == clock
    provisional = "".join(payload["text"] for _, payload in deltas)
    assert len(provisional) < len(ANSWER) and ANSWER.startswith(provisional)
    assert emitted[-1][1]["answer"] == ANSWER


def test_model_pause_does_not_hold_shared_lock(client, loaded, model):
    sign_in(client, "meera")
    file_id = sent_hits(loaded)[0]["file_id"]
    moved = []

    async def move_during_pause():
        if not moved:
            with fail_after(30):
                await to_thread.run_sync(pipeline.move, "meera", file_id, "HR/Updated", loaded,
                                         abandon_on_cancel=True)
            moved.append(True)

    model.before_fragment = move_during_pause
    terminal = events(post(client))[-1]
    assert moved and terminal[0] == "final"
    assert terminal[1]["sources"][0]["folder"] == "HR/Updated"


def assert_error(response, detail, outcome="failed"):
    assert events(response)[-1] == ("error", {"detail": detail})
    row, = rows()
    assert row["outcome"] == outcome
    return row


def test_deadline_closes_stalled_model(client, model, monkeypatch):
    sign_in(client, "rohan")
    monkeypatch.setattr(server.answer_stream, "GENERATION_TIMEOUT", 2)
    model.fragment_size = 14

    async def stall():
        if model.fragments_produced:
            await sleep_forever()

    model.before_fragment = stall
    assert_error(post(client), MODEL_FAILURE)
    assert model.closed and model.fragments_produced == 1


@pytest.mark.parametrize("failure", ["model", "json", "embed", "unexpected"])
def test_stream_errors(client, loaded, model, monkeypatch, failure):
    sign_in(client, "rohan")
    model.fragment_size = 14
    if failure == "model":
        model.raise_after = (1, ModelError(QUESTION))
    elif failure == "json":
        model.raw_text = '{"answer":"partial'
    elif failure == "embed":
        monkeypatch.setattr(loaded, "embed_query", Mock(side_effect=EmbeddingError(QUESTION)))
    else:
        model.raise_after = (1, RuntimeError(QUESTION))
    detail = {"embed": "Search is unavailable", "unexpected": "Internal error"}.get(failure, MODEL_FAILURE)
    row = assert_error(post(client), detail)
    if failure == "embed":
        assert not model.calls and row["sent_files"] is None
    else:
        assert model.closed and json.loads(row["sent_files"])


def test_prepare_failure_logs_only_exception_class(client, model, monkeypatch, caplog):
    sign_in(client, "rohan")
    question = "secret question text"
    monkeypatch.setattr(answers, "_prepare", Mock(side_effect=RuntimeError(question)))
    caplog.clear()
    response = post(client, question)
    assert events(response) == [("error", {"detail": "Internal error"})]
    row, = rows()
    assert row["outcome"] == "failed" and not model.calls
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert [record.getMessage() for record in errors] == ["Answer stream failed: RuntimeError"]
    assert errors[0].exc_info is None and "secret" not in caplog.text


def test_audit_start_failure_is_http_503(client, loaded, model, monkeypatch):
    sign_in(client, "rohan")
    reject_audit("INSERT", "WHEN NEW.action = 'question'")
    embed = Mock()
    monkeypatch.setattr(loaded, "embed_query", embed)
    response = post(client)
    assert response.status_code == 503 and response.json() == {"detail": "Audit log unavailable"}
    embed.assert_not_called()
    assert not model.calls and rows() == []


def test_audit_finish_failure_is_terminal_error(client, model):
    sign_in(client, "rohan")
    reject_audit("UPDATE", "WHEN NEW.outcome = 'answered'")
    assert_error(post(client), "Audit log unavailable", outcome="stopped")
    assert model.closed


async def disconnect(client, model, when):
    requested = asyncio.Event()
    messages = []
    body = {"type": "http.request", "body": json.dumps({"question": QUESTION}).encode(), "more_body": False}
    spec = "2.4" if when == "send error" else "2.3"
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": spec}, "http_version": "1.1",
        "method": "POST", "path": PATH, "query_string": b"", "scheme": "http",
        "headers": [
            (b"content-type", b"application/json"),
            (b"cookie", f"rv_session={client.cookies['rv_session']}".encode()),
            (b"x-csrf-token", client.headers["X-CSRF-Token"].encode()),
        ],
    }

    async def receive():
        nonlocal body
        if body:
            message, body = body, None
            return message
        await requested.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)
        chunk = message.get("body", b"")
        if when == "send error" and chunk.startswith(b"event: delta"):
            raise OSError("simulated disconnect")
        if ((when == "headers" and message["type"] == "http.response.start")
                or (when == "delta" and chunk.startswith(b"event: delta"))
                or (when == "final" and chunk.startswith(b"event: final"))):
            requested.set()
            await sleep_forever()

    async def wait_for_disconnect():
        requested.set()
        await sleep_forever()

    if when == "model start":
        model.before_fragment = wait_for_disconnect
    await asyncio.wait_for(client.app(scope, receive, send), timeout=30)
    assert messages[0]["status"] == 200
    return [item["body"] for item in messages if item.get("body")]


@pytest.mark.parametrize("when", ["headers", "model start", "delta", "send error", "final"])
def test_disconnect_finalises_exactly_one_row(client, model, when):
    sign_in(client, "rohan")
    body = asyncio.run(disconnect(client, model, when))
    row, = rows()
    assert row["outcome"] == ("answered" if when == "final" else "stopped")
    if when == "headers":
        assert not model.calls and not body
    else:
        assert model.closed
        assert body.pop(0) == b"event: started\ndata: {}\n\n"
        if when == "model start":
            assert not body and model.fragments_produced == 0
        elif when in ("delta", "send error"):
            assert len(body) == 1 and body[0].startswith(b"event: delta")
            assert model.fragments_produced < len(json.dumps(REPLY))
