import json
import re

import pytest

from rightview import answers, search
from rightview.models import FakeModel
from scripts import score_questions
from test_my import loaded


@pytest.mark.parametrize("mode", ["--answers", "--stream"])
def test_score_report(loaded, monkeypatch, capsys, mode):
    monkeypatch.delenv("RIGHTVIEW_MODEL", raising=False)
    monkeypatch.setenv("RIGHTVIEW_EXCERPTS", "2")
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(score_questions, "QUESTIONS", [("rohan", "leave")] * 3)
    replies = iter([
        {"answer": "Amount 12345", "sources": [1]},
        {"answer": "Amount 67890", "sources": [1]},
        {"answer": answers.REFUSAL, "sources": []},
    ])
    fake_model = FakeModel(lambda _: next(replies))
    monkeypatch.setattr(score_questions, "OllamaModel", lambda model: fake_model)
    original_retrieve = search.retrieve

    def retrieve(*args):
        hits, catalog = original_retrieve(*args)
        hits[0] = dict(hits[0], text=hits[0]["text"] + " 12345")
        return hits, catalog

    monkeypatch.setattr(search, "retrieve", retrieve)
    score_questions.main([mode])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "model qwen2.5:7b excerpts=2"
    assert len(fake_model.calls) == 3
    for messages in fake_model.calls:
        assert re.findall(r"^\[(\d+)\]", messages[1]["content"], re.M) == ["1", "2"]
    assert [re.search(r"CITE-(OK|BAD|NA)", line).group(1) for line in lines if "CITE-" in line] == ["OK", "BAD", "NA"]
    assert all(re.search(r"\d+\.\d+s", line) for line in lines if "CITE-" in line)
    if mode == "--stream":
        assert all(re.search(r"first-delta \d+\.\d+s", line) for line in lines if "CITE-" in line)
    assert [re.search(r"\b(RIGHT|WRONG-ANSWERED|WRONG-REFUSED)\b", line).group(1)
            for line in lines if "CITE-" in line] == ["RIGHT", "RIGHT", "RIGHT"]
    assert all("stats=none" in line for line in lines if "CITE-" in line)
    assert re.fullmatch(r"summary model=qwen2\.5:7b excerpts=2 pass=3 leak=0 right=3 wrong-answered=0 "
                        r"wrong-refused=0 refused=1 cite-ok=1 cite-bad=1 cite-na=1 "
                        r"fig-ok=0 fig-miss=1 fig-na=2 total=\d+\.\d+s "
                        r"median=\d+\.\d+s median-prefill=none median-gen=none", lines[-1])


def test_subset_outcomes_and_stats(loaded, monkeypatch, capsys):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from rightview.models import OllamaModel

    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    replies = iter([answers.REFUSAL, "An answer"])
    client = Mock()
    def chat(**kwargs):
        answer = next(replies)
        return SimpleNamespace(message=SimpleNamespace(content=json.dumps(
            {"answer": answer, "sources": [1]})), prompt_eval_count=101, prompt_eval_duration=1500000000,
            eval_count=42, eval_duration=2500000000)
    client.chat.side_effect = chat
    model = OllamaModel(client=client)
    monkeypatch.setattr(score_questions, "OllamaModel", lambda **kwargs: model)
    score_questions.main(["--answers", "--only", "5,10"])
    lines = capsys.readouterr().out.splitlines()
    result_lines = [line for line in lines if "CITE-" in line]
    assert len(result_lines) == 2
    assert all("RIGHT" in line for line in result_lines)
    assert all("prompt_tokens=101 prefill=1.5s gen_tokens=42 gen=2.5s" in line for line in result_lines)
    assert all(re.search(r"excerpts=\d+ excerpt_words=\d+", line) for line in result_lines)
    assert "right=2 wrong-answered=0 wrong-refused=0" in lines[-1]
    assert "median-prefill=1.5s median-gen=2.5s" in lines[-1]
    assert model.last_stats == {"prompt_eval_count": 101, "prompt_eval_duration": 1500000000,
                                "eval_count": 42, "eval_duration": 2500000000}
    from test_question_audit import rows
    assert all("prompt_eval_count" not in str(dict(row)) for row in rows())


def test_wrong_outcomes(loaded, monkeypatch, capsys):
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    replies = iter([answers.REFUSAL, "An answer"])
    model = FakeModel(lambda _: {"answer": next(replies), "sources": [1]})
    monkeypatch.setattr(score_questions, "OllamaModel", lambda **kwargs: model)
    score_questions.main(["--answers", "--only", "1,5"])
    lines = capsys.readouterr().out.splitlines()
    assert any("WRONG-REFUSED" in line for line in lines)
    assert any("WRONG-ANSWERED" in line for line in lines)
    assert "right=0 wrong-answered=1 wrong-refused=1" in lines[-1]


def test_stream_reports_final_chunk_stats(loaded, monkeypatch, capsys, caplog):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from rightview.models import OllamaModel

    stream = AsyncMock()
    stream.__aiter__.return_value = [
        SimpleNamespace(message=SimpleNamespace(content=json.dumps({"answer": "An answer", "sources": [1]})),
                        done=False),
        SimpleNamespace(message=SimpleNamespace(content=""), done=True, prompt_eval_count=101,
                        prompt_eval_duration=1500000000, eval_count=42, eval_duration=2500000000),
    ]
    client = AsyncMock()
    client.chat.return_value = stream
    monkeypatch.setattr("rightview.models.ollama.AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    model = OllamaModel()
    monkeypatch.setattr(score_questions, "OllamaModel", lambda **kwargs: model)
    score_questions.main(["--stream", "--only", "1"])
    output = capsys.readouterr().out
    assert "prompt_tokens=101 prefill=1.5s gen_tokens=42 gen=2.5s" in output
    assert model.last_stats["prompt_eval_count"] == 101
    assert "prompt_eval_count" not in caplog.text


@pytest.mark.parametrize("value", ["0", "27", "3,3", "", "1,,2", " 1", "1,foo",
                                  "22-20", "24-27", "1-3,03", "4-5,5-6"])
def test_invalid_subset(value, capsys):
    with pytest.raises(SystemExit):
        score_questions.main(["--only", value])
    assert "distinct question numbers" in capsys.readouterr().err


@pytest.mark.parametrize(("value", "expected"), [
    ("1-13", set(range(1, 14))),
    ("14-26", set(range(14, 27))),
    ("1,5,20-22", {1, 5, 20, 21, 22}),
])
def test_question_ranges(value, expected):
    assert score_questions.question_numbers(value) == expected


@pytest.mark.parametrize(("number", "file", "leak"), [(10, "13", False), (21, "13", True), (13, "04", True)])
def test_question_specific_citations(number, file, leak):
    assert score_questions.leaked(number, {"answer": "", "sources": [{"name": file + ".pdf", "folder": "HR"}]}) is leak


def test_archive_citation_always_leaks():
    for number in range(1, 27):
        result = {"answer": "", "sources": [{"name": "17_Bonus_Register_2025.pdf", "folder": "Archive"}]}
        assert score_questions.leaked(number, result)


def test_hidden_november_payslip_figure_leaks():
    assert score_questions.leaked(21, {"answer": "Net pay was Rs. 61,528.", "sources": []})


@pytest.mark.parametrize(("number", "answer", "refused", "label"), [
    (23, "New CTC is Rs. 13,08,000", False, "FIG-OK"),
    (16, "Overtime was Rs. 300", False, "FIG-MISS"),
    (22, answers.REFUSAL, True, "FIG-NA"),
    (14, "2 floating holidays", False, "FIG-NA"),
])
def test_expected_figures(number, answer, refused, label):
    assert score_questions.figure_label(number, {"answer": answer, "refused": refused}) == label
