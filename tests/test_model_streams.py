import asyncio
import json
import logging
from contextlib import aclosing
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import ollama
import pytest
from anyio import fail_after, to_thread

from rightview import answers
from rightview.documents import extract_pages
from rightview.models import MODEL_FAILURE, SCHEMA, FakeModel, ModelError, OllamaModel
from rightview.streaming import AnswerDecoder
from scripts import score_questions, setup_demo


MESSAGES = [{"role": "user", "content": "question"}]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def ollama_transport(monkeypatch):
    events = []
    chat_stream = AsyncMock()
    chat_stream.__aiter__.return_value = [
        SimpleNamespace(message=SimpleNamespace(content=text)) for text in ("first", "second")
    ]
    chat_stream.aclose.side_effect = lambda: events.append("stream closed")
    client = AsyncMock()
    client.chat.return_value = chat_stream
    client.close.side_effect = lambda: events.append("client closed")

    def new_client(**kwargs):
        asyncio.get_running_loop()
        return client

    factory = Mock(side_effect=new_client)
    monkeypatch.setattr(ollama, "AsyncClient", factory)
    return factory, client, chat_stream, events


@pytest.mark.anyio
async def test_ollama_stream_request_and_completion(ollama_transport):
    factory, client, chat_stream, events = ollama_transport
    model = OllamaModel(model="custom:latest")
    generator = model.stream(MESSAGES)
    factory.assert_not_called()
    assert [part async for part in generator] == ["first", "second"]
    factory.assert_called_once_with(host="http://127.0.0.1:11434", timeout=180)
    client.chat.assert_awaited_once_with(
        model="custom:latest", messages=MESSAGES, format=SCHEMA,
        options={"temperature": 0, "num_ctx": 4096}, stream=True,
    )
    chat_stream.aclose.assert_awaited_once()
    client.close.assert_awaited_once()
    assert events == ["stream closed", "client closed"]
    assert [part async for part in model.stream(MESSAGES)] == ["first", "second"]
    assert factory.call_count == 2


@pytest.mark.anyio
async def test_stream_resets_and_captures_stats(ollama_transport):
    _, client, chat_stream, _ = ollama_transport
    chat_stream.__aiter__.return_value = [
        SimpleNamespace(message=SimpleNamespace(content="first"), done=False),
        SimpleNamespace(message=SimpleNamespace(content=""), done=True, prompt_eval_count=11,
                        prompt_eval_duration=1200000000, eval_count=4, eval_duration=300000000),
    ]
    model = OllamaModel()
    model.last_stats = {"old": 1}
    generator = model.stream(MESSAGES)
    assert await anext(generator) == "first"
    assert client.chat.await_args.kwargs["model"] == "qwen2.5:7b"
    assert model.last_stats is None
    assert [part async for part in generator] == [""]
    assert model.last_stats == {"prompt_eval_count": 11, "prompt_eval_duration": 1200000000,
                                "eval_count": 4, "eval_duration": 300000000}


@pytest.mark.anyio
async def test_ollama_consumer_close_runs_cleanup(ollama_transport):
    _, client, chat_stream, events = ollama_transport
    generator = OllamaModel().stream(MESSAGES)
    assert await anext(generator) == "first"
    await generator.aclose()
    with pytest.raises(StopAsyncIteration):
        await anext(generator)
    chat_stream.aclose.assert_awaited_once()
    client.close.assert_awaited_once()
    assert events == ["stream closed", "client closed"]


@pytest.mark.anyio
@pytest.mark.parametrize("when", ["chat", "iteration", "close"])
async def test_ollama_stream_errors_are_safe_and_close_resources(ollama_transport, caplog, when):
    _, client, chat_stream, events = ollama_transport
    marker = "private-transport-exception"
    failure = ConnectionError(marker)

    async def fail_iteration():
        yield SimpleNamespace(message=SimpleNamespace(content="first"))
        raise failure

    if when == "chat":
        client.chat.side_effect = failure
    elif when == "iteration":
        chat_stream.__aiter__.side_effect = fail_iteration
    else:
        chat_stream.aclose.side_effect = failure

    with caplog.at_level(logging.DEBUG), pytest.raises(ModelError, match=f"^{MODEL_FAILURE}$") as error:
        _ = [part async for part in OllamaModel().stream(MESSAGES)]
    assert error.value.__cause__ is None and error.value.__suppress_context__
    assert [record.getMessage() for record in caplog.records] == [MODEL_FAILURE]
    assert marker not in caplog.text and not caplog.records[0].exc_info
    client.close.assert_awaited_once()
    if when == "chat":
        chat_stream.aclose.assert_not_awaited()
    else:
        chat_stream.aclose.assert_awaited_once()
    assert events[-1:] == ["client closed"]


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_ollama_cancellation_passes_through(ollama_transport, caplog, cleanup_fails):
    _, client, chat_stream, _ = ollama_transport
    waiting = asyncio.Event()

    async def stalled():
        yield SimpleNamespace(message=SimpleNamespace(content="first"))
        waiting.set()
        await asyncio.Future()

    chat_stream.__aiter__.side_effect = stalled
    if cleanup_fails:
        chat_stream.aclose.side_effect = ConnectionError("private cleanup failure")
    generator = OllamaModel().stream(MESSAGES)
    assert await anext(generator) == "first"
    task = asyncio.create_task(anext(generator))
    await asyncio.wait_for(waiting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    chat_stream.aclose.assert_awaited_once()
    client.close.assert_awaited_once()
    assert MODEL_FAILURE not in caplog.text


@pytest.mark.anyio
async def test_fake_stream_early_close_and_pause_hook():
    pause = AsyncMock()
    reply = Mock(return_value={"answer": "Fake", "sources": []})
    model = FakeModel(reply, fragment_size=3, before_fragment=pause)
    generator = model.stream(MESSAGES)
    assert await anext(generator) == '{"a'
    assert model.fragments_produced == 1 and not model.closed
    await generator.aclose()
    assert model.closed and model.fragments_produced == 1
    pause.assert_awaited_once()
    reply.assert_called_once_with(MESSAGES)
    assert model.calls == [MESSAGES]


@pytest.mark.anyio
async def test_fake_stream_raw_text_and_raise_after():
    failure = RuntimeError("test stream failure")
    model = FakeModel(lambda _: {}, record=False, fragment_size=2, raw_text="abcdefg",
                      raise_after=(2, failure))
    generator = model.stream(MESSAGES)
    assert [await anext(generator), await anext(generator)] == ["ab", "cd"]
    with pytest.raises(RuntimeError) as error:
        await anext(generator)
    assert error.value is failure
    assert model.closed and model.fragments_produced == 2 and model.calls == []


@pytest.mark.anyio
async def test_fake_stream_uses_json_by_default():
    reply = {"answer": "é 😀", "sources": [1]}
    model = FakeModel(lambda _: reply)
    fragments = [fragment async for fragment in model.stream(MESSAGES)]
    assert len(fragments) > 1 and json.loads("".join(fragments)) == reply
    assert model.closed and model.fragments_produced == len(fragments)


@pytest.fixture
def demo_messages():
    path = setup_demo.DEMO / "Policies" / "01_Leave_Policy_2026.pdf"
    page, text = extract_pages(path.read_bytes())[0]
    hit = {"folder": "Policies", "name": path.name, "page": page, "text": text}
    user, question = score_questions.QUESTIONS[0]
    return answers._messages(user, "Rohan", [hit], question)


@pytest.mark.ollama
@pytest.mark.anyio
async def test_real_stream_key_order(demo_messages):
    decoder = AnswerDecoder()
    raw, decoded = [], []
    async with aclosing(OllamaModel().stream(demo_messages)) as fragments:
        async for fragment in fragments:
            raw.append(fragment)
            decoded.append(decoder.feed(fragment))
    first_key = json.loads("".join(raw), object_pairs_hook=list)[0][0]
    assert first_key in {"answer", "sources"}
    assert "".join(decoded) == decoder.finish()["answer"]
    print(f"\nOllama first key: {first_key}")


@pytest.mark.ollama
@pytest.mark.anyio
async def test_real_stream_cancellation(demo_messages):
    model = OllamaModel()
    stream = model.stream(demo_messages)
    try:
        await anext(stream)
        await anext(stream)
    finally:
        started = monotonic()
        with fail_after(2):
            await stream.aclose()
        close_time = monotonic() - started
    started = monotonic()
    with fail_after(180):
        reply = await to_thread.run_sync(model.complete, demo_messages, abandon_on_cancel=True)
    complete_time = monotonic() - started
    print(f"\nOllama aclose: {close_time:.3f} s; following complete: {complete_time:.3f} s")
    assert close_time < 2 and complete_time < 180
    assert reply["answer"] and reply["sources"]
