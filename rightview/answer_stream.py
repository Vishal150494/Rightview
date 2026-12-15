import json
import logging
from functools import partial
from time import monotonic

from anyio import CancelScope, current_time, fail_after, to_thread
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.requests import ClientDisconnect

from . import answers, store
from .embeddings import EmbeddingError
from .lock import locked
from .models import MODEL_FAILURE, ModelError
from .streaming import AnswerDecoder


logger = logging.getLogger(__name__)
GENERATION_TIMEOUT = 180
DELTA_INTERVAL = 0.5


def _event(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


@locked
def _finalize(row_id, sent, counts, reply, recheck):
    result, outcome = answers._refusal(), "refused"
    if sent:
        current = recheck() if reply is not None else None
        if current is None:
            outcome = "revoked"
        else:
            result = answers._finish(reply, sent, current)
            outcome = "refused" if result["refused"] else "answered"
    store.finish_question(row_id, outcome, sent_files=sent, cited_files=result["sources"], **counts)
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


async def _events(row_id, username, question, personal, embedder, model, excerpts=5):
    sent = None
    counts = dict(scope_file_count=None, excluded_chunk_count=None, below_floor_count=None)
    try:
        sent, catalog, folder, counts = await to_thread.run_sync(
            answers._prepare, username, question, embedder, personal, None, excerpts)
        recheck = partial(answers._recheck, username, question, personal, None, sent, catalog)
        reply = None
        if sent:
            check_access = locked(recheck)
            decoder = AnswerDecoder()
            buffer = []
            last_release = None
            messages = answers._messages(username, folder, sent, question)
            deadline = current_time() + GENERATION_TIMEOUT
            fragments = model.stream(messages)
            try:
                while (fragment := await _next_fragment(fragments, deadline)) is not None:
                    text = decoder.feed(fragment)
                    if text:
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
        result = await to_thread.run_sync(_finalize, row_id, sent, counts, reply, recheck)
    except store.AuditError:
        yield _event("error", {"detail": store.AUDIT_FAILURE})
        return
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

    try:
        await to_thread.run_sync(partial(
            store.finish_question, row_id, "failed", sent_files=sent, cited_files=[], **counts))
    except store.AuditError:
        detail = store.AUDIT_FAILURE
    yield _event("error", {"detail": detail})


async def _cleanup(body, row_id):
    with CancelScope(shield=True):
        try:
            # The generator may be suspended at a yield if sending the event was interrupted.
            await body.aclose()
        finally:
            try:
                await to_thread.run_sync(store.stop_question, row_id)
            except store.AuditError:
                logger.error(store.AUDIT_FAILURE)


class _AnswerResponse(StreamingResponse):
    async def __call__(self, scope, receive, send):
        completed = False
        try:
            await super().__call__(scope, receive, send)
            completed = True
        except ClientDisconnect:
            pass
        finally:
            if not completed:
                # Starlette skips the background task if sending raised or the response was cancelled.
                await self.background()


def response(row_id, username, question, personal, embedder, model, *, excerpts=5):
    body = _events(row_id, username, question, personal, embedder, model, excerpts)
    return _AnswerResponse(body, media_type="text/event-stream",
                           headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
                           background=BackgroundTask(_cleanup, body, row_id))
