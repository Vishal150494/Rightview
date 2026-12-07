import json
import re

import ollama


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


class OllamaModel:
    def __init__(self, client=None):
        self.client = client

    def complete(self, messages):
        try:
            if self.client is None:
                self.client = ollama.Client(host="http://127.0.0.1:11434", timeout=180)
            response = self.client.chat(
                model="llama3.2:3b", messages=messages, format=SCHEMA,
                options={"temperature": 0, "num_ctx": 4096},
            )
            reply = json.loads(response.message.content)
            if (not isinstance(reply, dict) or reply.keys() != {"answer", "sources"}
                    or not isinstance(reply["answer"], str)
                    or not isinstance(reply["sources"], list)
                    or any(type(n) is not int for n in reply["sources"])):
                raise ValueError
            reply["answer"].encode("utf-8")
            return reply
        except Exception:
            raise ModelError(MODEL_FAILURE) from None


class FakeModel:
    def __init__(self, reply, *, record=True):
        self.reply = reply
        self.calls = []
        self.record = record

    def complete(self, messages):
        if self.record:
            self.calls.append(messages)
        return self.reply(messages)


def quote_first(messages):
    text = messages[1]["content"].split("\n[1] ", 1)[1].split("\n", 1)[1].strip()
    return {"answer": re.split(r"(?<=[.!?])\s|\n\n", text, maxsplit=1)[0], "sources": [1]}
