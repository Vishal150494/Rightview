import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rightview import answers, server, store
from rightview.documents import chunk_pages, extract_pages
from rightview.models import FakeModel
from rightview.rows import narrowed_to_named_row, wrong_row
from test_access import SETTINGS
from test_my import loaded
from test_search_api import sign_in


DIRECTORY = Path(__file__).resolve().parents[1] / "demo/Policies/03_Employee_Directory.pdf"
QUESTION = "What is Vikram Shah's extension number?"
ROW = "Vikram Shah Finance Controller Finance 120"


def hits():
    return [{"text": chunk.text} for chunk in chunk_pages(extract_pages(DIRECTORY.read_bytes()))]


def test_directory_rows_stay_on_their_own_lines():
    lines = hits()[0]["text"].splitlines()
    assert ROW in lines
    assert "Sandeep Kulkarni Plant Head Operations 201" in lines


@pytest.mark.parametrize("answer", ["201", "Vikram Shah's extension number is 201.", "214"])
def test_neighbouring_value_is_caught(answer):
    assert wrong_row(QUESTION, answer, hits())


@pytest.mark.parametrize("question, answer", [
    (QUESTION, "120"),
    (QUESTION, "Vikram Shah's extension is 120, not 201."),
    ("Who should Rohan Mehta call in HR, and on what extension?", "Meera Iyer, extension 105."),
    ("What is the extension of Vikram Shah's manager?", "201"),
    (QUESTION, "I can't find that in documents you can access."),
    ("Is Vikram Shah's extension lower than Sandeep Kulkarni's?", "201"),
    ("What is the Plant Head's extension?", "201"),
    ("What is Vikram Shah's notice period?", "60 days"),
])
def test_other_answers_are_left_alone(question, answer):
    assert not wrong_row(question, answer, hits())


@pytest.mark.parametrize("question, answer", [
    ("what is vikram shah's extension?", "201"),
    ("What is Vikram's extension number?", "201"),
    ("What is the extension number of Vikram Shah?", "201 [1]"),
    (QUESTION, "As of November 2026, it is 201."),
])
def test_other_phrasings_are_caught(question, answer):
    assert wrong_row(question, answer, hits())


def test_another_table_without_that_heading_does_not_switch_the_check_off():
    register = {"text": "Name Bonus\nVikram Shah Finance 90000\nVikram Shah Payroll 80000\nMeera Iyer HR 70000"}
    assert wrong_row(QUESTION, "201", hits() + [register])


def test_a_form_that_mentions_the_name_is_not_a_table():
    payslip = [{"text": "Employee Rohan Mehta 1187\nBasic Salary 45000\nNet Pay 60974"}]
    assert not wrong_row("What was Rohan Mehta's net pay?", "60974", payslip)


def test_narrowed_excerpt_keeps_only_the_named_row():
    text = narrowed_to_named_row(QUESTION, hits())[0]["text"]
    assert ROW in text and "Name Role Department Extension" in text
    assert "201" not in text.split("Extension\n", 1)[1]


def neighbour_model(second="120"):
    """Misreads the next row while it is in front of it, like the 7B model did in B4."""
    def reply(messages):
        prompt = messages[1]["content"]
        number = "201" if "Sandeep Kulkarni" in prompt else second
        directory = next(n for n in range(1, 51) if re.search(rf"\[{n}\] [^\n]*Employee_Directory", prompt))
        return {"answer": f"Vikram Shah's extension number is {number}.", "sources": [directory]}
    return FakeModel(reply)


@pytest.mark.parametrize("second, expected", [("120", "number is 120."), ("201", answers.REFUSAL)])
def test_answer_asks_again_with_the_named_row(loaded, monkeypatch, second, expected):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    model = neighbour_model(second)
    result = answers.answer("rohan", QUESTION, loaded, model, False, excerpts=50)
    assert len(model.calls) == 2
    assert result["answer"].endswith(expected) and result["refused"] == (expected == answers.REFUSAL)


def test_ask_does_not_retry_the_named_row_after_access_is_revoked(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    directory = next(row["id"] for row in store.ready_files() if row["name"] == DIRECTORY.name)
    model = neighbour_model()
    complete = model.complete

    def revoke_on_first_reply(messages):
        reply = complete(messages)
        if len(model.calls) == 1:
            assert reply["answer"].endswith("201.")
            store.set_override("admin", directory, [])
        return reply

    monkeypatch.setattr(model, "complete", revoke_on_first_reply)
    with TestClient(server.create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "rohan")
        response = client.post("/api/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert len(model.calls) == 1
    assert response.json() == {"answer": answers.REFUSAL, "refused": True, "sources": []}
    assert store.read_audit(action="question")[0][0]["outcome"] == "revoked"


def test_stream_final_event_carries_the_corrected_value(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    model = neighbour_model()
    with TestClient(server.create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "rohan")
        text = client.post("/api/ask/stream", json={"question": QUESTION}).text
    final = json.loads(text.strip().split("\n\n")[-1].split("data: ", 1)[1])
    assert len(model.calls) == 2
    assert "120" in final["answer"] and "201" not in final["answer"]
