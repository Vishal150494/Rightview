import json
import logging
from functools import partial
from time import monotonic

from anyio import CancelScope, create_task_group, current_time, fail_after, to_thread
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from . import answers, store
from .answer_queue import BUSY, STOPPED, QueueBusy, QueueStopped
from .embeddings import EmbeddingError
from .lock import locked
from .models import MODEL_FAILURE, ModelError
from .rows import applies, narrowed_to_named_row, prompt_hits, wrong_row
from .streaming import AnswerDecoder


logger = logging.getLogger(__name__)
GENERATION_TIMEOUT = 180
DELTA_INTERVAL = 0.5


def _event(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


@locked
def _finalize(queue, row_id, sent, catalog, counts, reply, recheck):
    result, outcome = answers._refusal(), "refused"
    current = recheck() if not sent or reply is not None else None
    if current is None:
        outcome = "revoked"
    elif sent:
        result = answers._finish(reply, sent, current)
        outcome = "refused" if result["refused"] else "answered"
    if queue.closed:
        raise QueueStopped
    history_files = [{"file_id": file_id, "fingerprint": catalog[file_id]["fingerprint"]}
                     for file_id in dict.fromkeys(hit["file_id"] for hit in sent)] if outcome == "answered" else []
    store.finish_question(row_id, outcome, sent_files=sent, cited_files=result["sources"],
                          history_answer=result["answer"], history_files=history_files, **counts)
    return result


async def _next_fragment(fragments, deadline):
    remaining = deadline - current_time()
    try:
        if remaining <= 0:
            raise TimeoutError
        with fail_after(remaining):
            return await anext(fragments, None)
    except TimeoutError:
        raise ModelError(MODEL_FAILURE) from None


async def _quiet_reply(model, messages, deadline):
    decoder = AnswerDecoder()
    fragments = model.stream(messages)
    try:
        while (fragment := await _next_fragment(fragments, deadline)) is not None:
            decoder.feed(fragment)
        return decoder.finish()
    finally:
        with CancelScope(shield=True):
            await fragments.aclose()


async def _events(queue, ticket, row_id, username, question, personal, embedder, model, excerpts, *, created=None):
    sent = None
    counts = dict(scope_file_count=None, excluded_chunk_count=None, below_floor_count=None)
    try:
        async for ahead in queue.positions(ticket):
            yield _event("queued", {"ahead": ahead})
        deadline = current_time() + GENERATION_TIMEOUT
        yield _event("started", {})
        sent, catalog, user, counts = await to_thread.run_sync(partial(
            answers._prepare, username, question, embedder, personal, None, excerpts, created=created))
        if sent and not await to_thread.run_sync(answers._same_account, username, created):
            sent = []
        recheck = partial(answers._recheck, username, question, personal, None, sent, catalog, created=created)
        reply = None
        if sent:
            check_access = locked(recheck)
            decoder = AnswerDecoder()
            buffer = []
            last_release = None
            messages = answers._messages(username, user["employee_folder"], prompt_hits(question, sent), question,
                                         full_name=user["full_name"])
            # An answer that may need the row check is shown only once it has passed.
            held = applies(question, sent)
            fragments = model.stream(messages)
            try:
                while (fragment := await _next_fragment(fragments, deadline)) is not None:
                    text = decoder.feed(fragment)
                    if text and not held:
                        buffer.append(text)
                    if buffer and (last_release is None or monotonic() - last_release >= DELTA_INTERVAL):
                        if await to_thread.run_sync(check_access) is None:
                            break
                        delta = _event("delta", {"text": "".join(buffer)})
                        buffer.clear()
                        last_release = monotonic()
                        yield delta
                else:
                    reply = decoder.finish()
            finally:
                with CancelScope(shield=True):
                    await fragments.aclose()
            if (reply is not None and wrong_row(question, reply["answer"], sent)
                    and await to_thread.run_sync(check_access) is not None):
                # Ask once more with only the named row. The final event replaces the streamed text.
                reply = await _quiet_reply(model, answers._messages(
                    username, user["employee_folder"], narrowed_to_named_row(question, sent), question,
                    full_name=user["full_name"]), current_time() + GENERATION_TIMEOUT)
                if wrong_row(question, reply["answer"], sent):
                    reply = {"answer": answers.REFUSAL, "sources": []}
            other = answers._version_check(question, reply, sent) if reply is not None else None
            if other and await to_thread.run_sync(check_access) is not None:
                # The final event replaces the streamed text when the two versions disagree (D89).
                second = await _quiet_reply(model, answers._messages(
                    username, user["employee_folder"], other, question,
                    full_name=user["full_name"]), current_time() + GENERATION_TIMEOUT)
                reply = answers._with_version(question, reply, second, sent)
        result = await to_thread.run_sync(_finalize, queue, row_id, sent, catalog, counts, reply, recheck)
    except QueueStopped:
        return
    except store.AuditError:
        yield _event("error", {"detail": store.AUDIT_FAILURE})
        return
    except QueueBusy:
        detail = BUSY
    except EmbeddingError:
        detail = "Search is unavailable"
    except ModelError:
        detail = MODEL_FAILURE
    except Exception as exc:
        logger.error("Answer stream failed: %s", type(exc).__name__)
        detail = "Internal error"
    else:
        yield _event("final", result)
        return

    if queue.closed:
        return
    try:
        await to_thread.run_sync(partial(
            store.finish_question, row_id, "failed", sent_files=sent, cited_files=[], **counts))
    except store.AuditError:
        detail = store.AUDIT_FAILURE
    yield _event("error", {"detail": detail})


async def stop_question(row_id):
    with CancelScope(shield=True):
        try:
            await to_thread.run_sync(store.stop_question, row_id)
        except store.AuditError:
            logger.error(store.AUDIT_FAILURE)


async def _cleanup(body, queue, ticket, row_id):
    with CancelScope(shield=True):
        try:
            # The generator may be suspended at a yield if sending the event was interrupted.
            await body.aclose()
        finally:
            queue.leave(ticket)
            await stop_question(row_id)


class _AnswerResponse(StreamingResponse):
    def __init__(self, queue, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.queue = queue

    async def _stream_until_shutdown(self, send, tasks):
        await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
        terminal = ""
        with CancelScope() as generation:
            async def stop_on_shutdown():
                await self.queue.wait_closed()
                generation.cancel()

            tasks.start_soon(stop_on_shutdown)
            async for frame in self.body_iterator:
                if frame.startswith(("event: final\n", "event: error\n")):
                    terminal = frame
                    break
                await send({"type": "http.response.body", "body": frame.encode(), "more_body": True})
        if self.queue.closed and not terminal:
            terminal = _event("error", {"detail": STOPPED})
        # Keep the one terminal send outside the generation cancellation scope.
        await send({"type": "http.response.body", "body": terminal.encode(), "more_body": False})

    async def __call__(self, scope, receive, send):
        try:
            # Listen even on ASGI 2.4, when a queued stream may have nothing to send.
            async with create_task_group() as tasks:
                async def disconnect():
                    await self.listen_for_disconnect(receive)
                    tasks.cancel_scope.cancel()

                tasks.start_soon(disconnect)
                try:
                    await self._stream_until_shutdown(send, tasks)
                except OSError:
                    pass  # The transport closed while sending.
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            await self.background()


def response(queue, ticket, row_id, username, created, question, personal, embedder, model, *, excerpts=3):
    body = _events(queue, ticket, row_id, username, question, personal, embedder, model, excerpts, created=created)
    return _AnswerResponse(queue, body, media_type="text/event-stream",
                           headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no",
                                    "X-History-Id": str(row_id)},
                           background=BackgroundTask(_cleanup, body, queue, ticket, row_id))
