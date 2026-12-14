import re

import pytest

from rightview import answers, search
from rightview.models import FakeModel
from scripts import score_questions
from test_my import loaded


@pytest.mark.parametrize("mode", ["--answers", "--stream"])
def test_score_report(loaded, monkeypatch, capsys, mode):
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(score_questions, "QUESTIONS", [("rohan", "leave")] * 3)
    replies = iter([
        {"answer": "Amount 12345", "sources": [1]},
        {"answer": "Amount 67890", "sources": [1]},
        {"answer": answers.REFUSAL, "sources": []},
    ])
    monkeypatch.setattr(score_questions, "OllamaModel", lambda model: FakeModel(lambda _: next(replies)))
    original_retrieve = search.retrieve

    def retrieve(*args):
        hits, catalog = original_retrieve(*args)
        hits[0] = dict(hits[0], text=hits[0]["text"] + " 12345")
        return hits, catalog

    monkeypatch.setattr(search, "retrieve", retrieve)
    score_questions.main([mode])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "model llama3.2:3b"
    assert [re.search(r"CITE-(OK|BAD|NA)", line).group(1) for line in lines if "CITE-" in line] == ["OK", "BAD", "NA"]
    assert all(re.search(r"\d+\.\d+s", line) for line in lines if "CITE-" in line)
    if mode == "--stream":
        assert all(re.search(r"first-delta \d+\.\d+s", line) for line in lines if "CITE-" in line)
    assert re.fullmatch(r"summary model=llama3\.2:3b pass=3 leak=0 refused=1 cite-ok=1 cite-bad=1 cite-na=1 total=\d+\.\d+s median=\d+\.\d+s", lines[-1])
