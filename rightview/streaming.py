import json

from .models import MODEL_FAILURE, ModelError, validate_reply


_SPACE = " \t\r\n"
_HEX = "0123456789abcdefABCDEF"
_CLOSING = {"{": "}", "[": "]", '"': '"'}


def _invalid_constant(_):
    raise ValueError


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


class AnswerDecoder:
    """Decode the top-level answer string as the model's JSON arrives."""

    def __init__(self):
        self._fragments = []
        self._broken = False
        self._state = "start"
        self._key = None
        self._keys = set()
        self._escape = ""
        self._token = []
        self._ends = []
        self._token_escape = False

    def feed(self, fragment: str) -> str:
        self._fragments.append(fragment)
        if self._broken:
            return ""
        answer = []
        for char in fragment:
            try:
                decoded = self._read(char)
            except (ValueError, RecursionError):
                self._broken = True
                break
            if decoded:
                answer.append(decoded)
        return "".join(answer)

    def finish(self) -> dict:
        try:
            reply = json.loads("".join(self._fragments), object_pairs_hook=_unique_object)
            if self._broken:
                raise ValueError
            return validate_reply(reply)
        except (ValueError, RecursionError):
            raise ModelError(MODEL_FAILURE) from None

    def _read(self, char):
        if self._state == "answer":
            return self._read_answer(char)
        if self._state in ("key token", "value token") and self._read_token(char):
            return
        if char in _SPACE:
            return

        state = self._state
        if state == "start" and char == "{":
            self._state = "first key"
        elif state in ("first key", "key") and char == '"':
            self._start_token("key token", char)
        elif state == "colon" and char == ":":
            self._state = "value"
        elif state == "value":
            if self._key == "answer":
                if char != '"':
                    raise ValueError
                self._state = "answer"
            elif char in '{["-0123456789tfn':
                self._start_token("value token", char)
            else:
                raise ValueError
        elif state == "after value" and char == ",":
            self._state = "key"
        elif state in ("first key", "after value") and char == "}":
            self._state = "done"
        else:
            raise ValueError

    def _start_token(self, state, char):
        self._state = state
        self._token = []
        self._read_token(char)

    def _read_token(self, char):
        """Find a key or skipped value's boundary, then parse just that token."""
        if self._token and not self._ends and char in _SPACE + ",}]":
            self._finish_token()
            return False  # A scalar's delimiter still belongs to the object.

        self._token.append(char)
        if self._ends and self._ends[-1] == '"':
            if self._token_escape:
                self._token_escape = False
            elif char == "\\":
                self._token_escape = True
            elif char == '"':
                self._ends.pop()
                if not self._ends:
                    self._finish_token()
        elif char in _CLOSING:
            self._ends.append(_CLOSING[char])
        elif char in "]}":
            if not self._ends or self._ends.pop() != char:
                raise ValueError
            if not self._ends:
                self._finish_token()
        return True

    def _finish_token(self):
        value = json.loads("".join(self._token), parse_constant=_invalid_constant)
        if self._state == "key token":
            if value in self._keys:
                raise ValueError
            self._key = value
            self._keys.add(value)
            self._state = "colon"
        else:
            self._state = "after value"
        self._token.clear()

    def _read_answer(self, char):
        if self._escape:
            return self._read_escape(char)
        if char == '"':
            self._state = "after value"
        elif char == "\\":
            self._escape = char
        elif ord(char) < 0x20 or 0xD800 <= ord(char) <= 0xDFFF:
            raise ValueError
        else:
            return char

    def _read_escape(self, char):
        self._escape += char
        size = len(self._escape)
        if size == 2:
            if char == "u":
                return
        elif size in (7, 8):
            # After an escaped high surrogate, only another Unicode escape can follow.
            if char != "\\u"[size - 7]:
                raise ValueError
            return
        elif char not in _HEX:
            raise ValueError

        if size not in (2, 6, 12):
            return
        decoded = json.loads('"' + self._escape + '"')
        if size == 6 and 0xD800 <= ord(decoded) <= 0xDBFF:
            return  # Keep the high surrogate buffered until the pair is complete.
        decoded.encode("utf-8")
        self._escape = ""
        return decoded
