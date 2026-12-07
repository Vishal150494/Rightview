import json
import random

import pytest

from rightview import streaming
from rightview.models import MODEL_FAILURE, ModelError


ANSWER = 'Quotes: "sources": [1], backslash: \\, braces: { and }, newline:\n tab:\t é 😀'
PAYLOADS = [
    json.dumps({"answer": ANSWER, "sources": [1]}, indent=2, ensure_ascii=True),
    json.dumps({"sources": [2], "answer": ANSWER}, indent=2, ensure_ascii=False),
    r'{"\u0061nswer":"\/\b\f\r\u00e9\ud83d\ude00","sources":[]}',
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_decoding_at_every_split_and_random_splits(payload):
    expected = json.loads(payload)
    rng = random.Random(18)
    splits = [[cut] for cut in range(len(payload) + 1)]
    splits.extend(sorted(rng.sample(range(len(payload)), 8)) for _ in range(8))
    splits.append(list(range(len(payload))))
    for cuts in splits:
        boundaries = [0, *cuts, len(payload)]
        decoder = streaming.AnswerDecoder()
        answer = "".join(decoder.feed(payload[i:j]) for i, j in zip(boundaries, boundaries[1:]))
        assert answer == expected["answer"]
        assert decoder.finish() == expected


def test_incomplete_escapes_emit_only_after_completion():
    decoder = streaming.AnswerDecoder()
    assert decoder.feed('{"answer":"ok') == "ok"
    for fragment in ('\\', 'u', '00', 'e'):
        assert decoder.feed(fragment) == ""
    assert decoder.feed("9") == "é"
    for fragment in (r"\ud83d", "\\", "ud", "e0"):
        assert decoder.feed(fragment) == ""
    assert decoder.feed('0","sources":[]}') == "😀"
    assert decoder.finish()["answer"] == "oké😀"


@pytest.mark.parametrize("payload", [
    "private",
    "[]",
    "{}",
    '{"answer":3,"sources":[]}',
    '{"answer":"private","sources":[true]}',
    '{"answer":"private","sources":["1"]}',
    '{"answer":"private","sources":3}',
    '{"answer":"private","sources":[],"extra":1}',
    r'{"answer":"\ud800","sources":[]}',
    '{"answer":"partial',
    '{"answer":"complete but truncated object","sources":[1]',
    '{"answer":"first","answer":"second","sources":[]}',
    '{"answer":"first","sources":[],"sources":[]}',
])
def test_finish_rejects_invalid_replies(payload):
    decoder = streaming.AnswerDecoder()
    decoder.feed(payload)
    with pytest.raises(ModelError, match=f"^{MODEL_FAILURE}$") as error:
        decoder.finish()
    assert error.value.__suppress_context__


@pytest.mark.parametrize("broken", [r"\q", r"\u00za", r"\ud83dX", r"\ude00", "\n", "\ud800"])
def test_malformed_string_stops_emission(broken):
    decoder = streaming.AnswerDecoder()
    assert decoder.feed('{"answer":"ok') == "ok"
    assert decoder.feed(broken + 'hidden') == ""
    assert decoder.feed('also hidden","sources":[]}') == ""
    with pytest.raises(ModelError):
        decoder.finish()


@pytest.mark.parametrize("prefix", [
    '{"sources":[1,],',
    '{"sources":[{"nested": invalid}],',
    '{"sources":[}],"other":0,',
    '{"sources":-Infinity,',
    '{"answer":{},"sources":[],',
])
def test_broken_json_or_non_string_answer_emits_nothing(prefix):
    decoder = streaming.AnswerDecoder()
    assert decoder.feed(prefix + '"answer":"hidden"}') == ""
    with pytest.raises(ModelError):
        decoder.finish()


def test_skips_nested_values_without_treating_nested_keys_as_the_answer():
    decoder = streaming.AnswerDecoder()
    payload = r'{"sources":[{"answer":"ignored", "key":[["escaped \" ] }"]]}],"answer":"actual"}'
    assert "".join(map(decoder.feed, payload)) == "actual"
    with pytest.raises(ModelError):
        decoder.finish()


def test_second_answer_is_never_emitted():
    decoder = streaming.AnswerDecoder()
    assert decoder.feed('{"answer":"first",') == "first"
    assert decoder.feed(r'"\u0061nswer":"second","sources":[]}') == ""
    with pytest.raises(ModelError):
        decoder.finish()
