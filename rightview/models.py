import json
import logging
import re

import ollama
from anyio import CancelScope


class ModelError(Exception):
    pass


MODEL_FAILURE = "Answers are unavailable"
SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["answer", "sources"],
    "additionalProperties": False,
}


def validate_reply(reply):
    if (not isinstance(reply, dict) or reply.keys() != {"answer", "sources"}
            or not isinstance(reply["answer"], str)
            or not isinstance(reply["sources"], list)
            or any(type(n) is not int for n in reply["sources"])):
        raise ValueError
    reply["answer"].encode("utf-8")
    return reply


class OllamaModel:
    def __init__(self, client=None, model="llama3.2:3b"):
        self.client = client
        self.model = model
        self.last_stats = None

    def _save_stats(self, response):
        fields = ("prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration")
        self.last_stats = {field: value if type(value := getattr(response, field, None)) is int else None
                           for field in fields}

    def complete(self, messages):
        self.last_stats = None
        try:
            if self.client is None:
                self.client = ollama.Client(host="http://127.0.0.1:11434", timeout=180)
            response = self.client.chat(
                model=self.model, messages=messages, format=SCHEMA,
                options={"temperature": 0, "num_ctx": 4096},
            )
            result = validate_reply(json.loads(response.message.content))
            self._save_stats(response)
            return result
        except Exception:
            raise ModelError(MODEL_FAILURE) from None

    async def stream(self, messages):
        self.last_stats = None
        try:
            client = ollama.AsyncClient(host="http://127.0.0.1:11434", timeout=180)
            chat = None
            interrupted = False
            try:
                chat = await client.chat(
                    model=self.model, messages=messages, format=SCHEMA,
                    options={"temperature": 0, "num_ctx": 4096}, stream=True,
                )
                async for chunk in chat:
                    if getattr(chunk, "done", False):
                        self._save_stats(chunk)
                    yield chunk.message.content
            except BaseException as error:
                interrupted = not isinstance(error, Exception)
                raise
            finally:
                try:
                    with CancelScope(shield=True):
                        try:
                            if chat is not None:
                                await chat.aclose()
                        finally:
                            await client.close()
                except Exception:
                    # Preserve cancellation or generator close if cleanup also failed.
                    if not interrupted:
                        raise
        except Exception:
            logging.getLogger(__name__).error(MODEL_FAILURE)
            raise ModelError(MODEL_FAILURE) from None


class FakeModel:
    def __init__(self, reply, *, record=True, fragment_size=4, raw_text=None,
                 before_fragment=None, raise_after=None):
        if fragment_size < 1:
            raise ValueError("Fragment size must be positive")
        self.reply = reply
        self.calls = []
        self.record = record
        self.fragment_size = fragment_size
        self.raw_text = raw_text
        self.before_fragment = before_fragment
        self.raise_after = raise_after
        self.closed = False
        self.fragments_produced = 0

    def complete(self, messages):
        if self.record:
            self.calls.append(messages)
        return self.reply(messages)

    async def stream(self, messages):
        produced = self.fragments_produced = 0
        self.closed = False
        try:
            reply = self.complete(messages)
            text = json.dumps(reply) if self.raw_text is None else self.raw_text
            while True:
                if self.raise_after is not None and produced == self.raise_after[0]:
                    raise self.raise_after[1]
                start = produced * self.fragment_size
                if start >= len(text):
                    return
                if self.before_fragment is not None:
                    await self.before_fragment()
                produced += 1
                self.fragments_produced = produced
                yield text[start:start + self.fragment_size]
        finally:
            self.closed = True


def quote_first(messages):
    text = messages[1]["content"].split("\n[1] ", 1)[1].split("\n", 1)[1].strip()
    return {"answer": re.split(r"(?<=[.!?])\s|\n\n", text, maxsplit=1)[0], "sources": [1]}
