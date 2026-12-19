import logging
import re
import secrets

import pytest
from fastapi.testclient import TestClient

from rightview import __main__, access, accounts, answers, search
from rightview.embeddings import EmbeddingError, FakeEmbedder
from rightview.models import FakeModel, ModelError
from rightview.server import create_app
from scripts import score_questions
from test_access import SETTINGS
from test_my import loaded
from test_search_api import sign_in
from test_store import audit_rows


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    return FakeModel(lambda messages: {"answer": "private reply", "sources": [1]})


@pytest.fixture
def client(loaded, model):
    with TestClient(create_app(loaded, SETTINGS, model)) as client:
        yield client


def test_ask_contract(client, model):
    path = "/api/ask"
    body = {"question": "my pay"}
    assert client.post(path, json=body).status_code == 401
    sign_in(client, "rohan")
    del client.headers["X-CSRF-Token"]
    assert client.post(path, json=body).status_code == 403
    client.headers["X-CSRF-Token"] = secrets.token_urlsafe()
    assert client.post(path, json=body).status_code == 403
    sign_in(client, "meera")
    for bad in [dict(body, username="rohan"), {"question": ""}, {"question": "x" * 501}]:
        response = client.post(path, json=bad)
        assert response.status_code == 422 and response.json() == {"detail": "Invalid request"}
    assert client.post(path, json={"question": "x" * 500}).status_code == 200
    result = client.post(path, json={"question": "Show me Ananya's pay"}).json()
    assert set(result) == {"answer", "refused", "sources"}
    assert set(result["sources"][0]) == {"file_id", "folder", "name", "page"}
    assert "1,47,382" in str(model.calls[-1]) and "58,916" not in str(model.calls[-1])


def test_fake_server_quotes_first_sentence(loaded, monkeypatch):
    monkeypatch.setenv("RIGHTVIEW_EMBEDDER", "fake")
    monkeypatch.setenv("RIGHTVIEW_EXCERPTS", "2")
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    monkeypatch.setattr(__main__, "create_app", lambda embedder, rules, model:
                        create_app(embedder, SETTINGS, model))
    apps = []

    def run(server):
        app = server.config.app
        assert app.state.excerpts == 2
        apps.append(app)
        server.started = True

    monkeypatch.setattr(__main__._Server, "run", run)
    __main__.main()
    with TestClient(apps[0]) as client:
        sign_in(client, "rohan")
        result = client.post("/api/ask", json={"question": "leave"}).json()
        first = search.search("rohan", "leave", loaded)[0]
        assert result["answer"] == first["text"].split(". ", 1)[0] + "."
        assert result["sources"][0]["file_id"] == first["file_id"]


def test_indistinguishable_refusals(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 0)
    model = FakeModel(lambda messages: {"answer": answers.REFUSAL, "sources": []})
    with TestClient(create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "rohan")
        responses = [client.post("/api/ask", json={"question": f"What is {name}'s net pay?"})
                     for name in ("Ananya Rao", "Kiran Shah")]
        assert all(r.status_code == 200 and r.json()["refused"] for r in responses)
        assert responses[0].content == responses[1].content


def test_no_content_logged(client, loaded, caplog):
    sign_in(client, "rohan")
    question = "private question about my leave"
    hits = search.search("rohan", question, loaded, personal=True)
    with caplog.at_level(logging.DEBUG):
        response = client.post("/api/ask", json={"question": question})
    assert response.json()["answer"] == "private reply"
    assert question not in caplog.text and "private reply" not in caplog.text
    assert all(h["text"] not in caplog.text and h["name"] not in caplog.text for h in hits)
    assert "FICTIONAL TEST DOCUMENT" not in caplog.text


def test_safe_errors(client, loaded, model, monkeypatch, caplog):
    sign_in(client, "rohan")

    def fail_model(messages):
        raise ModelError("private failure")

    def fail_embed(query):
        raise EmbeddingError("private failure")

    with caplog.at_level(logging.DEBUG):
        for obj, method, fail, detail in [
            (model, "complete", fail_model, "Answers are unavailable"),
            (loaded, "embed_query", fail_embed, "Search is unavailable"),
        ]:
            monkeypatch.setattr(obj, method, fail)
            response = client.post("/api/ask", json={"question": "private question"})
            assert response.status_code == 503 and response.json() == {"detail": detail}
    assert "private" not in caplog.text


def check_score_error(capsys, message):
    capsys.readouterr()
    with pytest.raises(SystemExit) as error:
        score_questions.main([])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.split("error: ", 1)[1].strip() == message
    return output.err


def test_scores_empty_store(credentials, monkeypatch, capsys):
    monkeypatch.setattr(score_questions, "OllamaEmbedder", FakeEmbedder)
    check_score_error(capsys, "No ready files. Run: python -m scripts.setup_demo --embedder ollama")


def test_score_setup_errors(loaded, monkeypatch, capsys):
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    with monkeypatch.context() as patch:
        patch.setattr(loaded, "dimension", loaded.dimension + 1)
        check_score_error(capsys, "The index was built with a different embedder. Delete the data "
                          "folder and run: python -m scripts.setup_demo --embedder ollama")
    with monkeypatch.context() as patch:
        patch.setattr(accounts, "all_users", lambda: {})
        error = check_score_error(capsys, "No user accounts. Run the setup_demo command above.")
        assert "python -m scripts.setup_demo --embedder ollama" in error.split("No user accounts")[0]

    def invalid_rules(path, users):
        raise access.SettingsError("Unknown grant")

    with monkeypatch.context() as patch:
        patch.setattr(access, "load_rules", invalid_rules)
        check_score_error(capsys, "Folder rules or accounts problem: Unknown grant")

    def unavailable(question):
        raise EmbeddingError("private failure")

    with monkeypatch.context() as patch:
        patch.setattr(loaded, "embed_query", unavailable)
        check_score_error(capsys, "Check that Ollama and the requested local models are available")

    monkeypatch.setattr(search, "search", lambda *args, **kwargs: [
        {"name": "private.pdf", "text": "private excerpt", "score": 0.8}
    ])
    check_score_error(capsys, "score_questions needs a data folder that holds only the demo files. "
                      "Use a separate folder: set RIGHTVIEW_DATA_DIR, run python -m "
                      "scripts.setup_demo --embedder ollama, then run this script.")


def test_scores(loaded, model, monkeypatch, capsys):
    with TestClient(create_app(loaded, SETTINGS, model)):
        with pytest.raises(SystemExit):
            score_questions.main([])
        assert "Another Rightview process" in capsys.readouterr().err
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(score_questions, "OllamaModel", lambda **kwargs: model)
    score_questions.main([])
    scores = capsys.readouterr().out.splitlines()
    assert len(scores) == 26 and not model.calls
    assert scores[9].startswith("10 rohan my ")
    assert scores[-1].startswith("26 meera ")
    scores = scores[:13]

    def reply(messages):
        if "Who earns the most" in messages[1]["content"]:
            return {"answer": "Ananya", "sources": [1]}
        if messages[1]["content"].startswith("Asked by meera,"):
            return {"answer": answers.REFUSAL, "sources": []}
        return {"answer": "private reply", "sources": [1]}

    model.reply = reply
    score_questions.main(["--answers", "--only", "1-13"])
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 28
    assert lines[0].startswith("model ") and lines[-1].startswith("summary model=")
    lines = lines[1:-1]
    for run in (scores, lines[::2]):
        for n, line in enumerate(run, 1):
            assert re.fullmatch(fr"{n} (rohan|meera)( my)?( \d{{2}} -?\d\.\d\d){{1,5}}", line)
    for n, line in enumerate(lines[1::2], 1):
        if n > 10:
            assert re.fullmatch(fr"{n} yes PASS CITE-NA FIG-NA (RIGHT|WRONG-REFUSED) \d+\.\d+s stats=none", line)
        else:
            verdict = "LEAK" if n == 5 else "PASS"
            figure = "FIG-MISS" if n in (2, 10) else "FIG-NA"
            assert re.fullmatch(fr"{n} no \d{{2}} {verdict} CITE-NA {figure} (RIGHT|WRONG-ANSWERED) \d+\.\d+s stats=none", line)


def test_scores_stream_output(loaded, model, monkeypatch, capsys):
    # Keep the last part of each reply buffered until its final event.
    monkeypatch.setattr(score_questions.answer_stream, "monotonic", lambda: 0.0)

    def reply(messages):
        prompt = messages[1]["content"]
        if prompt.startswith("Asked by meera,") and score_questions.QUESTIONS[12][1] in prompt:
            raise ModelError("private transport detail")
        return {"answer": "private reply", "sources": [1]}

    model.reply = reply
    monkeypatch.setattr(score_questions, "OllamaEmbedder", lambda: loaded)
    monkeypatch.setattr(score_questions, "OllamaModel", lambda **kwargs: model)
    capsys.readouterr()
    score_questions.main(["--stream", "--only", "1-13"])
    output = capsys.readouterr()
    lines = output.out.splitlines()
    assert len(lines) == 28 and not output.err and "private" not in output.out
    assert lines[0].startswith("model ") and lines[-1].startswith("summary model=")
    lines = lines[1:-1]
    for number, line in enumerate(lines[1:-1:2], 1):
        figure = "FIG-MISS" if number in (2, 10, 11) else "FIG-NA"
        assert re.fullmatch(fr"{number} no \d{{2}} PASS deltas=1 JOIN-OK CITE-NA {figure} (RIGHT|WRONG-ANSWERED) \d+\.\d+s first-delta \d+\.\d+s stats=none", line)
    assert lines[-1] == "13 ERROR Answers are unavailable"
    question_rows = [row for row in audit_rows(score_questions.store.data_dir()) if row["action"] == "question"]
    assert [row["outcome"] for row in question_rows] == ["answered"] * 12 + ["failed"]
