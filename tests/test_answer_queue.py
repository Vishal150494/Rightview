import asyncio
import json

import pytest

from rightview import answer_queue, answer_stream, answers, store
from rightview.models import MODEL_FAILURE, ModelError
from test_ask_stream import QUESTION, client, model
from test_my import loaded
from test_question_audit import rows
from test_search_api import sign_in


BUSY = {"detail": "Rightview is busy. Try again in a minute."}
STOPPED = {"detail": "Rightview was stopped. Try again when it's back."}


class Request:
    def __init__(self, client, question, path="/api/ask/stream"):
        self.frames = asyncio.Queue()
        self.disconnect = asyncio.Event()
        self.body = []
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1", "method": "POST", "path": path,
            "query_string": b"", "scheme": "http",
            "headers": [
                (b"content-type", b"application/json"),
                (b"cookie", f"rv_session={client.cookies['rv_session']}".encode()),
                (b"x-csrf-token", client.headers["X-CSRF-Token"].encode()),
            ],
        }
        self.task = asyncio.create_task(client.app(scope, self.receive, self.send))
        self.request_body = json.dumps({"question": question}).encode()

    async def receive(self):
        if self.request_body is not None:
            body, self.request_body = self.request_body, None
            return {"type": "http.request", "body": body}
        await self.disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(self, message):
        if message["type"] == "http.response.start":
            self.status = message["status"]
        elif chunk := message.get("body"):
            self.body.append(chunk)
            if chunk.startswith(b"event: "):
                event, data = chunk.splitlines()[:2]
                self.frames.put_nowait((event[7:].decode(), json.loads(data[6:])))

    async def expect(self, name, data):
        assert await self.frames.get() == (name, data)

    async def finish(self):
        await self.task
        return self.status


def run(scenario):
    # Reached only when something is stuck; the Windows runner can pause for many seconds.
    asyncio.run(asyncio.wait_for(scenario(), timeout=60))


def hold_first(model, error=None):
    entered, release = asyncio.Event(), asyncio.Event()
    model.fragment_size = 400

    async def hold():
        if len(model.calls) == 1:
            entered.set()
            await release.wait()
            if error is not None:
                raise error

    model.before_fragment = hold
    return entered, release


def test_shutdown_stops_running_and_waiting_streams(client, model, caplog):
    sign_in(client, "rohan")

    async def scenario():
        entered, _ = hold_first(model)
        first = Request(client, QUESTION)
        await first.expect("started", {})
        await entered.wait()
        second = Request(client, QUESTION + " waiting")
        await second.expect("queued", {"ahead": 1})
        queue = client.app.state.answer_queue
        assert queue.close() == 2
        for request in (first, second):
            await request.expect("error", STOPPED)
            assert await request.finish() == 200
            assert request.frames.empty()
        assert not queue._tickets
        assert [row["outcome"] for row in rows()] == ["stopped", "stopped"]
        assert len(model.calls) == 1 and model.closed
        assert not [record for record in caplog.records if record.levelno >= 40]

    run(scenario)


def test_shutdown_refuses_waiting_json_and_late_questions(client, model, monkeypatch):
    sign_in(client, "rohan")
    begin = store.begin_question
    waiting_question = QUESTION + " JSON"

    async def scenario():
        entered, _ = hold_first(model)
        accepted = asyncio.Event()
        loop = asyncio.get_running_loop()

        def record(username, question, personal, *args, **kwargs):
            row_id = begin(username, question, personal, *args, **kwargs)
            if question == waiting_question:
                loop.call_soon_threadsafe(accepted.set)
            return row_id

        monkeypatch.setattr(store, "begin_question", record)
        first = Request(client, QUESTION)
        await entered.wait()
        waiting = Request(client, waiting_question, "/api/ask")
        await accepted.wait()
        assert client.app.state.answer_queue.close() == 2
        for request in (waiting, Request(client, "Late"), Request(client, "Late JSON", "/api/ask")):
            assert await request.finish() == 503
            assert json.loads(b"".join(request.body)) == STOPPED
        await first.finish()
        assert [row["outcome"] for row in rows()] == ["stopped", "stopped"]
        assert len(model.calls) == 1

    run(scenario)


def test_shutdown_leaves_running_json_to_finish(client, model):
    from threading import Event

    sign_in(client, "rohan")

    async def scenario():
        entered = asyncio.Event()
        release = Event()
        loop = asyncio.get_running_loop()
        reply = model.reply

        def hold(messages):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(timeout=5)
            return reply(messages)

        model.reply = hold
        running = Request(client, QUESTION, "/api/ask")
        await entered.wait()
        try:
            waiting = Request(client, QUESTION + " waiting")
            await waiting.expect("queued", {"ahead": 1})
            assert client.app.state.answer_queue.close() == 1
            await waiting.expect("error", STOPPED)
            await waiting.finish()
            assert not running.task.done()
        finally:
            release.set()
        assert await running.finish() == 200
        assert [row["outcome"] for row in rows()] == ["answered", "stopped"]

    run(scenario)


@pytest.mark.parametrize("ending", ["final", "error", "revoked", "disconnect"])
def test_next_stream_waits_until_the_first_turn_ends(client, model, monkeypatch, ending):
    sign_in(client, "rohan")

    async def scenario():
        if ending == "revoked":
            recheck = answers._recheck
            monkeypatch.setattr(answers, "_recheck",
                                lambda *args, **kwargs: None if args[1] == QUESTION else recheck(*args, **kwargs))
        error = ModelError(MODEL_FAILURE) if ending == "error" else None
        entered, release = hold_first(model, error)
        first = Request(client, QUESTION)
        await first.expect("started", {})
        await entered.wait()
        second = Request(client, QUESTION + " again")
        await second.expect("queued", {"ahead": 1})
        assert len(model.calls) == 1 and second.frames.empty()
        if ending == "disconnect":
            first.disconnect.set()
        else:
            release.set()
        await first.finish()
        await second.expect("started", {})
        await second.finish()
        assert second.body[-1].startswith(b"event: final")
        assert len(model.calls) == 2
        expected = {"final": "answered", "error": "failed", "revoked": "revoked", "disconnect": "stopped"}
        assert [row["outcome"] for row in rows()] == [expected[ending], "answered"]

    run(scenario)


def test_generation_deadline_excludes_time_waiting(client, model, monkeypatch):
    sign_in(client, "rohan")

    async def scenario():
        entered, release = hold_first(model)
        first = Request(client, QUESTION)
        await entered.wait()
        # Wait longer than the deadline while queued; 1 s leaves slow runners time to answer.
        monkeypatch.setattr(answer_stream, "GENERATION_TIMEOUT", 1.0)
        second = Request(client, QUESTION + " again")
        await second.expect("queued", {"ahead": 1})
        await asyncio.sleep(1.2)
        release.set()
        await first.finish()
        await second.expect("started", {})
        await second.finish()
        assert second.body[-1].startswith(b"event: final")

    run(scenario)


def test_capacity_and_disconnect_while_waiting(client, model):
    sign_in(client, "rohan")

    async def scenario():
        entered, release = hold_first(model)
        first = Request(client, QUESTION)
        await entered.wait()
        waiting = []
        for ahead in range(1, 5):
            request = Request(client, f"{QUESTION} {ahead}")
            await request.expect("queued", {"ahead": ahead})
            waiting.append(request)
        for path in ("/api/ask/stream", "/api/ask"):
            rejected = Request(client, QUESTION + " overflow", path)
            assert await rejected.finish() == 503
            assert json.loads(b"".join(rejected.body)) == BUSY
        assert len(rows()) == 5
        waiting[0].disconnect.set()
        await waiting[0].finish()
        for ahead, request in enumerate(waiting[1:], start=1):
            await request.expect("queued", {"ahead": ahead})
        assert rows()[1]["outcome"] == "stopped"
        release.set()
        await first.finish()
        for request in waiting[1:]:
            await request.finish()
            assert request.body[-1].startswith(b"event: final")
        last = Request(client, QUESTION + " last")
        await last.expect("started", {})
        await last.finish()
        assert len(model.calls) == 5

    run(scenario)


@pytest.mark.parametrize("path", ["/api/ask/stream", "/api/ask"])
def test_wait_timeout(client, model, monkeypatch, path):
    sign_in(client, "rohan")
    # 1 s, not less: the ticket's clock starts at join, before the stream sends its first
    # "queued" frame, and slow Windows runners took over 0.15 s for that (Dec 17).
    monkeypatch.setattr(answer_queue, "QUEUE_TIMEOUT", 1.0)

    async def scenario():
        entered, release = hold_first(model)
        first = Request(client, QUESTION)
        await entered.wait()
        second = Request(client, QUESTION + " timeout", path)
        if path.endswith("/stream"):
            await second.expect("queued", {"ahead": 1})
            await second.expect("error", BUSY)
            assert await second.finish() == 200
        else:
            assert await second.finish() == 503
            assert json.loads(b"".join(second.body)) == BUSY
        assert rows()[1]["outcome"] == "failed"
        assert len(model.calls) == 1
        release.set()
        await first.finish()

    run(scenario)


def test_json_and_stream_share_fifo_with_search_ungated(client, model, monkeypatch):
    sign_in(client, "rohan")
    begin = store.begin_question
    questions = [QUESTION, QUESTION + " JSON", QUESTION + " stream"]

    async def scenario():
        entered, release = hold_first(model)
        json_accepted = asyncio.Event()
        loop = asyncio.get_running_loop()

        def record(username, question, personal, *args, **kwargs):
            row_id = begin(username, question, personal, *args, **kwargs)
            if question == questions[1]:
                loop.call_soon_threadsafe(json_accepted.set)
            return row_id

        monkeypatch.setattr(store, "begin_question", record)
        first = Request(client, questions[0])
        await entered.wait()
        direct = Request(client, questions[1], "/api/ask")
        await json_accepted.wait()
        third = Request(client, questions[2])
        await third.expect("queued", {"ahead": 2})
        search = Request(client, QUESTION, "/api/search")
        assert await search.finish() == 200
        assert not direct.task.done() and len(model.calls) == 1
        release.set()
        await first.finish()
        assert await direct.finish() == 200
        await third.finish()
        assert [messages[1]["content"].rsplit("Question: ", 1)[1] for messages in model.calls] == questions

    run(scenario)
