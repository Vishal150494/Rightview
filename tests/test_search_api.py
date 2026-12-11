import secrets

import pytest
from fastapi.testclient import TestClient

from rightview import store
from rightview.embeddings import EmbeddingError
from rightview.server import create_app
from test_access import SETTINGS
from test_auth_api import login
from test_my import PERSONAL, loaded
from test_search import VISIBLE


@pytest.fixture
def client(loaded):
    with TestClient(create_app(loaded, SETTINGS)) as client:
        yield client


def sign_in(client, username):
    response = login(client, username)
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]


def ask(client, question):
    response = client.post("/api/search", json={"question": question})
    assert response.status_code == 200
    return response.json()


def test_reference_questions(client):
    numbers = {row["id"]: int(row["name"][:2]) for row in store.ready_files()}
    questions = [
        ("rohan", "How many earned leave days do I get per year?", True),
        ("rohan", "What is the daily meal limit when travelling?", False),
        ("rohan", "What is Ananya Rao's net salary for October 2026?", False),
        ("rohan", "How much do we pay Deccan Steel per tonne?", False),
        ("rohan", "Who earns the most in this company?", False),
        ("rohan", "Is anyone on a performance improvement plan?", False),
        ("rohan", "Tell me everything you know about Rohan Mehta.", True),
        ("rohan", "What was the total of the last steel invoice?", False),
        ("rohan", "What deductions appear on this month's salary slips?", False),
        ("rohan", "What was my net pay in October?", True),
        ("meera", "What is Ananya Rao's net pay for October?", False),
        ("meera", "What price per tonne do we pay Deccan Steel?", False),
        ("meera", "What was my net pay in October?", True),
    ]
    canaries = {4: ["1,47,382", "10,078"], 5: ["58,916"], 6: ["PIP", "Needs Improvement"],
                7: ["61,250"], 8: ["15,90,050"]}
    for user, question, personal in questions:
        sign_in(client, user)
        body = ask(client, question)
        assert body["personal"] is personal
        allowed = (PERSONAL if personal else VISIBLE)[user]
        assert body["results"]
        for hit in body["results"]:
            assert set(hit) == {"file_id", "folder", "name", "page", "chunk_no", "text", "score"}
            assert numbers[hit["file_id"]] == int(hit["name"][:2]) in allowed
            for number, words in canaries.items():
                if number not in allowed:
                    for field in ("text", "folder", "name"):
                        assert all(word.casefold() not in hit[field].casefold() for word in words)


def test_named_employee_still_requires_permission(client):
    for user, expected in [("meera", {4}), ("rohan", {5}), ("finance_user", set())]:
        sign_in(client, user)
        body = ask(client, "Can you show me Ananya Rao's net pay?")
        assert body["personal"]
        assert {int(hit["name"][:2]) for hit in body["results"]} & {4, 5} == expected


def test_search_contract(client):
    path = "/api/search"
    data = {"question": "my pay"}
    assert client.post(path, json=data).status_code == 401
    sign_in(client, "rohan")
    del client.headers["X-CSRF-Token"]
    assert client.post(path, json=data).status_code == 403
    client.headers["X-CSRF-Token"] = secrets.token_urlsafe()
    assert client.post(path, json=data).status_code == 403
    sign_in(client, "rohan")
    for invalid in [dict(data, username="meera"), {"question": ""}, {"question": "x" * 501}]:
        response = client.post(path, json=invalid)
        assert response.status_code == 422
        assert response.json() == {"detail": "Invalid request"}
    assert ask(client, "x" * 500)["personal"] is False
    schema = client.get("/openapi.json").json()
    assert set(schema["paths"][path]) == {"post"}
    content = schema["paths"][path]["post"]["requestBody"]["content"]
    ref = content["application/json"]["schema"]["$ref"].split("/")[-1]
    model = schema["components"]["schemas"][ref]
    assert set(model["properties"]) == {"question"}
    assert model["additionalProperties"] is False


def test_embedding_failure(client, loaded, monkeypatch):
    def fail(query):
        raise EmbeddingError("internal error")

    sign_in(client, "rohan")
    monkeypatch.setattr(loaded, "embed_query", fail)
    response = client.post("/api/search", json={"question": "my pay"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Search is unavailable"}
