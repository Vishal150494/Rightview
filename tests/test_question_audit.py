import json
import logging
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from rightview import answers, index, pipeline, search, store
from rightview.embeddings import EmbeddingError
from rightview.models import FakeModel, ModelError, quote_first
from rightview.server import create_app
from scripts.score_questions import QUESTIONS
from test_access import SETTINGS
from test_my import PERSONAL, loaded
from test_search import VISIBLE
from test_search_api import sign_in
from test_store import audit_rows, root


def rows():
    return [row for row in audit_rows(store.data_dir()) if row["action"] == "question"]


def files(hits):
    return list({h["file_id"]: {k: h[k] for k in ("file_id", "folder", "name")}
                 for h in hits}.values())


@pytest.fixture
def model(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    return FakeModel(quote_first)


@pytest.fixture
def client(loaded, model):
    with TestClient(create_app(loaded, SETTINGS, model)) as client:
        yield client


def test_demo_questions(loaded, monkeypatch):
    model = FakeModel(quote_first)
    actual_search = index.search
    ready = {r["id"]: store.file_record(r["id"]) for r in store.ready_files()}

    def check_scope(vector, file_ids, limit):
        assert set(file_ids) == in_scope
        return actual_search(vector, file_ids, limit)

    monkeypatch.setattr(index, "search", check_scope)
    personal_questions = {1, 7, 10, 13, 14, 16, 22}
    for number, (username, question) in enumerate(QUESTIONS, 1):
        personal = number in personal_questions
        permitted = (PERSONAL if personal else VISIBLE)[username]
        in_scope = {i for i, r in ready.items() if int(r["name"][:2]) in permitted}
        result = answers.answer(username, question, loaded, model, search.is_personal(question))
        all_rows = rows()
        assert len(all_rows) == number
        row = all_rows[-1]
        assert (row["username"], row["question"], row["personal"]) == (username, question, personal)
        assert row["scope_file_count"] == len(permitted)
        assert row["excluded_chunk_count"] == sum(r["chunk_count"] for i, r in ready.items()
                                                  if i not in in_scope)
        sent = json.loads(row["sent_files"])
        cited = json.loads(row["cited_files"])
        assert all(item["file_id"] in in_scope and int(item["name"][:2]) in permitted for item in sent)
        assert cited == files(result["sources"])
        assert set(f["file_id"] for f in cited) <= set(f["file_id"] for f in sent)
        assert row["outcome"] == ("refused" if result["refused"] else "answered")


def test_scope_counts_for_all_demo_users(loaded):
    model = FakeModel(quote_first)
    question = "Leave policy"
    chunk_counts = {int(r["name"][:2]): store.file_record(r["id"])["chunk_count"]
                    for r in store.ready_files()}
    for username in VISIBLE:
        answers.answer(username, question, loaded, model, False)
    entries = rows()
    assert [r["scope_file_count"] for r in entries] == [0, 7, 7, 12, 9]
    assert [r["excluded_chunk_count"] for r in entries] == [
        sum(count for number, count in chunk_counts.items() if number not in allowed)
        for allowed in VISIBLE.values()
    ]


def test_below_floor(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 2)
    model = FakeModel(quote_first)
    assert answers.answer("rohan", "leave", loaded, model, False)["refused"]
    row, = rows()
    assert row["outcome"] == "refused" and row["below_floor_count"] > 0
    assert row["sent_files"] == row["cited_files"] == "[]"
    assert not model.calls


def test_invalid_citations(loaded, model):
    model.reply = lambda _: {"answer": "unsupported", "sources": [99]}
    assert answers.answer("rohan", "leave", loaded, model, False)["refused"]
    row, = rows()
    assert row["outcome"] == "refused" and json.loads(row["sent_files"])
    assert row["cited_files"] == "[]"


def test_move_revokes_answer(loaded, model):
    question = "my leave"
    hit = search.search("meera", question, loaded, personal=True)[0]

    def move(messages):
        pipeline.move("meera", hit["file_id"], "HR/Payslips/Rohan", loaded)
        return quote_first(messages)

    model.reply = move
    assert answers.answer("meera", question, loaded, model, True)["refused"]
    row, = rows()
    assert row["outcome"] == "revoked"
    assert files([hit])[0] in json.loads(row["sent_files"])
    assert row["cited_files"] == "[]"


def test_embedding_failure_has_pending_row_before_work(loaded, model, monkeypatch):
    def fail(question):
        row, = rows()
        assert row["question"] == question and row["outcome"] is None
        raise EmbeddingError("private embedding failure")

    monkeypatch.setattr(loaded, "embed_query", fail)
    with pytest.raises(EmbeddingError):
        answers.answer("rohan", "leave", loaded, model, False)
    row, = rows()
    assert row["outcome"] == "failed"
    assert all(row[key] is None for key in
               ("scope_file_count", "excluded_chunk_count", "below_floor_count", "sent_files"))
    assert row["cited_files"] == "[]" and not model.calls


def test_model_failure_keeps_sent_files(loaded, model):
    model.reply = Mock(side_effect=ModelError("private model failure"))
    with pytest.raises(ModelError):
        answers.answer("rohan", "leave", loaded, model, False)
    row, = rows()
    assert row["outcome"] == "failed" and json.loads(row["sent_files"])
    assert row["scope_file_count"] == 7 and row["cited_files"] == "[]"


def test_multiple_chunks_record_one_file(loaded, model):
    question = "leave travel travel meal meal"
    hits = search.search("rohan", question, loaded, limit=3)
    assert len(files(hits)) < len(hits)
    answers.answer("rohan", question, loaded, model, False)
    row, = rows()
    assert json.loads(row["sent_files"]) == files(hits)


def test_search_audit_matches_response(client, loaded, monkeypatch):
    sign_in(client, "rohan")
    question = "my leave"
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", 2)
    embed = loaded.embed_query

    def check(query):
        row, = rows()
        assert row["question"] == query and row["outcome"] is None
        return embed(query)

    monkeypatch.setattr(loaded, "embed_query", check)
    response = client.post("/api/search", json={"question": question})
    assert response.status_code == 200
    hits = response.json()["results"]
    row, = rows()
    assert (row["outcome"], row["username"], row["personal"]) == ("searched", "rohan", 1)
    assert row["scope_file_count"] == 7 and row["below_floor_count"] == len(hits) > 0
    assert json.loads(row["sent_files"]) == files(hits) and row["cited_files"] == "[]"


def test_rejected_requests_are_not_audited(client, caplog):
    question = "rejected-audit-question"
    with caplog.at_level(logging.DEBUG):
        for path in ("/api/ask", "/api/search"):
            assert client.post(path, json={"question": question}).status_code == 401
        sign_in(client, "rohan")
        for path in ("/api/ask", "/api/search"):
            assert client.post(path, headers={"X-CSRF-Token": ""},
                               json={"question": question}).status_code == 403
            assert client.post(path, json={"question": question, "extra": True}).status_code == 422
    assert rows() == [] and question not in caplog.text


def reject_audit(operation, condition=""):
    with store._catalog() as (db, _):
        db.execute(f"""CREATE TRIGGER deny_audit BEFORE {operation} ON audit {condition}
                       BEGIN SELECT RAISE(ABORT, 'do not show this'); END""")


def test_audit_insert_failure_stops_both_routes(client, loaded, model, monkeypatch, caplog):
    reject_audit("INSERT", "WHEN NEW.action = 'question'")
    embed = Mock()
    monkeypatch.setattr(loaded, "embed_query", embed)
    sign_in(client, "rohan")
    question = "insert-error-audit-question"
    with caplog.at_level(logging.DEBUG):
        for path in ("/api/ask", "/api/search"):
            response = client.post(path, json={"question": question})
            assert response.status_code == 503
            assert response.json() == {"detail": "Audit log unavailable"}
    embed.assert_not_called()
    assert not model.calls and not rows()
    assert question not in caplog.text and "do not show this" not in caplog.text


def test_audit_update_failure_withholds_answers_and_search_results(client, model, caplog):
    reject_audit("UPDATE")
    sign_in(client, "rohan")
    question = "update-error-audit-question"
    with caplog.at_level(logging.DEBUG):
        for path in ("/api/ask", "/api/search"):
            response = client.post(path, json={"question": question})
            assert response.status_code == 503
            assert response.json() == {"detail": "Audit log unavailable"}
    assert len(model.calls) == 1 and [r["outcome"] for r in rows()] == [None, None]
    assert question not in caplog.text and "do not show this" not in caplog.text


def test_audit_and_operational_log_privacy(client, loaded, model, monkeypatch, caplog):
    marker = "unique-model-answer-marker"
    question = "private-audit-question about leave"
    hits = search.search("rohan", question, loaded)
    model.reply = lambda _: {"answer": marker, "sources": [1]}
    sign_in(client, "rohan")
    with caplog.at_level(logging.DEBUG):
        assert client.post("/api/ask", json={"question": question}).json()["answer"] == marker
        assert client.post("/api/search", json={"question": question}).status_code == 200
        model.reply = Mock(side_effect=ModelError(question))
        assert client.post("/api/ask", json={"question": question}).status_code == 503
        monkeypatch.setattr(loaded, "embed_query", Mock(side_effect=EmbeddingError(question)))
        for path in ("/api/ask", "/api/search"):
            assert client.post(path, json={"question": question}).status_code == 503
        monkeypatch.setattr(loaded, "embed_query", Mock(side_effect=RuntimeError(question)))
        for path in ("/api/ask", "/api/search"):
            assert client.post(path, json={"question": question}).status_code == 500
    all_rows = audit_rows(store.data_dir())
    assert [r["outcome"] for r in rows()[:5]] == ["answered", "searched", "failed", "failed", "failed"]
    for value in [marker, *(hit["text"] for hit in hits)]:
        assert all(value not in str(column) for row in all_rows for column in row.values())
        assert value not in caplog.text
    assert question not in caplog.text


def test_startup_stops_only_unfinished_questions(loaded, caplog):
    with store._catalog() as (db, _):
        for outcome in (None, "searched"):
            db.execute("""INSERT INTO audit (occurred_at, username, action, question, outcome)
                          VALUES (CURRENT_TIMESTAMP, 'rohan', 'question', 'leave', ?)""", (outcome,))
    before = audit_rows(store.data_dir())
    with caplog.at_level(logging.DEBUG), TestClient(create_app(loaded, SETTINGS)):
        assert audit_rows(store.data_dir()) == [*before[:-2], {**before[-2], "outcome": "stopped"}, before[-1]]
    assert "stopped" not in caplog.text


def test_question_audit_never_creates_missing_catalog(root):
    with pytest.raises(store.AuditError, match="^Audit log unavailable$"):
        store.begin_question("rohan", "private audit question", False)
    assert not (root / "catalog.sqlite3").exists()
