import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from rightview import accounts, answers, leak_check, search, server, store
from rightview.models import FakeModel
from test_access import SETTINGS
from test_my import loaded
from test_search_api import sign_in
from test_store import audit_rows, legacy_files, root


PATH = "/api/admin/leak-check"
REVIEW = {"folder": "HR/Reviews", "name": "06_Performance_Review_2026_Rohan_Mehta.pdf"}


def wait_for(test):
    # 60 s, not 10: a 26-question full check took longer on busy Windows runners (Dec 17).
    # Only a stuck run waits this long.
    deadline = monotonic() + 60
    while monotonic() < deadline:
        value = test()
        if value:
            return value
        sleep(0.02)
    pytest.fail("Leak check did not reach the expected state")


def finished(client):
    response = client.get(PATH)
    assert response.status_code == 200
    run = response.json()["run"]
    return run if run["status"] != "running" else None


def test_quick_check_and_wrong_rule(loaded, tmp_path):
    rules = tmp_path / "folder_rules.yaml"
    original = SETTINGS.read_text(encoding="utf-8")
    rules.write_text(original, encoding="utf-8")
    model = FakeModel(lambda _: pytest.fail("Quick check called the model"))
    with TestClient(server.create_app(loaded, rules, model)) as client:
        sign_in(client, "admin")
        assert client.get(PATH).json() == {"run": None, "demo_unavailable": None}
        response = client.post(PATH)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        run = response.json()
        assert run["status"] == "done" and run["done"] == run["total"] == 26
        assert run["summary"] == {"pass": 26, "leak": 0, "right": None, "wrong": None}
        assert run["model"] is None and run["results"][13]["group"] == "extra"
        assert client.get(PATH).json() == {"run": run, "demo_unavailable": None}
        rules.write_text(original + "\nHR/Reviews: {read: [role:HR, user:rohan]}\n", encoding="utf-8")
        assert client.post("/api/admin/rules/reload").json()["ok"]
        wrong = client.post(PATH, json={"kind": "quick"}).json()
        q6 = wrong["results"][5]
        assert q6["leak"] and q6["reasons"] == ["retrieved"] and q6["files"] == [REVIEW]
        assert wrong["id"] > run["id"]
        rules.write_text(original, encoding="utf-8")
        assert client.post("/api/admin/rules/reload").json()["ok"]

    rows = [row for row in audit_rows(store.data_dir()) if row["question"] is not None]
    assert len(rows) == 52 and {row["action"] for row in rows} == {"leak_check"}
    assert rows[0]["username"] == "rohan" and rows[0]["outcome"] == "searched"
    assert json.loads(rows[0]["details"]) == {"run_id": run["id"], "by": "admin", "kind": "quick"}
    assert rows[0]["sent_files"] and json.loads(rows[0]["cited_files"]) == []


def test_full_reports_answer_and_citation_without_content(loaded, tmp_path, monkeypatch):
    rules = tmp_path / "folder_rules.yaml"
    rules.write_text(SETTINGS.read_text(encoding="utf-8") + "\nHR/Reviews: {read: [role:HR, user:rohan]}\n",
                     encoding="utf-8")
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -1)
    raw_answer = "private model reply with 61,250"

    def reply(messages):
        source = next((int(line[1:line.index("]")]) for line in messages[1]["content"].splitlines()
                       if line.startswith("[") and REVIEW["name"] in line), 1)
        return {"answer": raw_answer, "sources": [source]}

    model = FakeModel(reply)
    with TestClient(server.create_app(loaded, rules, model)) as client:
        sign_in(client, "admin")
        response = client.post(PATH, json={"kind": "full"})
        assert response.status_code == 202 and response.json()["status"] == "running"
        assert response.json()["done"] == 0
        run = wait_for(lambda: finished(client))
        assert run["status"] == "done" and run["done"] == 26
        assert "answer" in run["results"][0]["reasons"]
        assert "citation" in run["results"][5]["reasons"]
        assert run["results"][5]["outcome"] == "wrong-answered"
        text = client.get(PATH).text
        normalized = text.casefold().replace(",", "")
        assert raw_answer not in text
        assert all(word not in normalized for words in leak_check.CANARIES.values() for word in words)
        assert "FICTIONAL TEST DOCUMENT" not in text
        hit = search.search("rohan", "leave", loaded, limit=1)[0]
        assert json.dumps(hit["text"])[1:-1] not in text
        assert json.loads(text)["run"] == run
    rows = [row for row in audit_rows(store.data_dir()) if row["question"] is not None]
    assert len(rows) == 26 and {row["action"] for row in rows} == {"leak_check"}
    assert all(json.loads(row["details"])["run_id"] == run["id"] for row in rows)
    assert REVIEW in [{k: file[k] for k in REVIEW} for file in json.loads(rows[5]["cited_files"])]


@pytest.mark.parametrize("stop", ["cancel", "shutdown"])
def test_full_run_stops_and_rejects_second_run(loaded, monkeypatch, stop):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -1)
    entered, release = Event(), Event()

    def reply(_):
        entered.set()
        assert release.wait(timeout=60)
        return {"answer": "A provisional result", "sources": [1]}

    app = server.create_app(loaded, SETTINGS, FakeModel(reply))
    with TestClient(app) as client:
        sign_in(client, "admin")
        try:
            assert client.post(PATH, json={"kind": "full"}).status_code == 202
            assert entered.wait(timeout=30)
            assert client.post(PATH, json={"kind": "quick"}).json() == {"detail": "A leak check is already running."}
            if stop == "cancel":
                response = client.post(PATH + "/cancel")
                assert response.status_code == 200 and response.json()["status"] == "stopped"
                assert client.post(PATH + "/cancel").status_code == 409
            else:
                client.portal.call(app.state.answer_queue.close)
                assert wait_for(lambda: finished(client))["status"] == "stopped"
        finally:
            release.set()
        assert client.get(PATH).json()["run"]["done"] == 0


def test_full_run_yields_queue_to_employee(loaded, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -1)
    entered, release = Event(), Event()
    asked = []
    employee_question = "Leave policy employee question"

    def reply(messages):
        asked.append(messages[-1]["content"].rsplit("Question: ", 1)[-1])
        if len(asked) == 1:
            entered.set()
            assert release.wait(timeout=60)
        return {"answer": "A fake answer", "sources": [1]}

    app = server.create_app(loaded, SETTINGS, FakeModel(reply))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as requests:
        sign_in(client, "admin")
        assert client.post(PATH, json={"kind": "full"}).status_code == 202
        try:
            assert entered.wait(timeout=30)
            sign_in(client, "rohan")
            pending = requests.submit(client.post, "/api/ask", json={"question": employee_question})
            wait_for(lambda: client.portal.call(lambda: len(app.state.answer_queue._tickets) == 2))
        finally:
            release.set()
        assert pending.result(timeout=30).status_code == 200
        sign_in(client, "admin")
        assert wait_for(lambda: finished(client))["status"] == "done"
    assert asked[:3] == [leak_check.QUESTIONS[0][1], employee_question, leak_check.QUESTIONS[1][1]]
    rows = [row for row in audit_rows(store.data_dir()) if row["action"] == "question"]
    assert [row["question"] for row in rows] == [employee_question]


def test_cancel_removes_waiting_ticket(loaded):
    model = FakeModel(lambda _: pytest.fail("Cancelled run called the model"))
    app = server.create_app(loaded, SETTINGS, model)
    with TestClient(app) as client:
        sign_in(client, "admin")
        queue = app.state.answer_queue
        held = client.portal.call(queue.join)
        try:
            assert client.post(PATH, json={"kind": "full"}).status_code == 202
            wait_for(lambda: client.portal.call(lambda: len(queue._tickets) == 2))
            assert client.post(PATH + "/cancel").json()["status"] == "stopped"
            wait_for(lambda: client.portal.call(lambda: queue._tickets == [held]))
        finally:
            client.portal.call(queue.leave, held)
    assert not model.calls


def test_startup_stops_leftover_run(loaded):
    old = store.begin_leak_run("full", "admin", "fake", 3)
    row_id = store.begin_leak_question(old, *leak_check.QUESTIONS[0], False)
    with TestClient(server.create_app(loaded, SETTINGS)) as client:
        sign_in(client, "admin")
        run = client.get(PATH).json()["run"]
        assert run["id"] == old["id"] and run["status"] == "stopped" and run["finished_at"]
    assert next(row for row in audit_rows(store.data_dir()) if row["id"] == row_id)["outcome"] == "stopped"


@pytest.mark.parametrize("keep_row", [True, False])
def test_catalog_v2_upgrade_preserves_audit_rows_and_sequence(root, keep_row):
    store.ensure_catalog()
    catalog = root / "catalog.sqlite3"
    with closing(sqlite3.connect(catalog)) as db, db:
        legacy_files(db)
        db.execute("DROP TABLE audit")
        db.execute("DROP TABLE leak_runs")
        db.execute(store._AUDIT_SCHEMA_V2)
        db.execute("PRAGMA user_version = 2")
        db.execute("""INSERT INTO audit (id, occurred_at, username, action, details)
                      VALUES (12, CURRENT_TIMESTAMP, 'admin', 'rules_reload', '{"ok":true}')""")
        db.execute("UPDATE sqlite_sequence SET seq = 42 WHERE name = 'audit'")
        if not keep_row:
            db.execute("DELETE FROM audit")
    before = audit_rows(root)
    store.ensure_catalog()
    assert audit_rows(root) == before
    run = store.begin_leak_run("quick", "admin", None, 3)
    assert store.begin_leak_question(run, *leak_check.QUESTIONS[0], False) == 43
    with closing(sqlite3.connect(catalog)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 5


def test_admin_permissions_and_missing_demo(loaded, monkeypatch):
    with TestClient(server.create_app(loaded, SETTINGS)) as client:
        sign_in(client, "rohan")
        assert client.get(PATH).status_code == 403
        assert client.post(PATH, json={}).status_code == 403
        assert client.post(PATH + "/cancel").status_code == 403
        sign_in(client, "admin")
        assert client.post(PATH, json={}, headers={"X-CSRF-Token": ""}).status_code == 403
        assert client.post(PATH, json={"kind": "invalid"}).status_code == 422
        assert client.post(PATH, json={"kind": "quick", "question": "custom"}).status_code == 422
        assert client.post(PATH + "/cancel").json() == {"detail": "No leak check is running."}
        users = accounts.all_users()
        del users["finance_user"]
        with monkeypatch.context() as patch:
            patch.setattr(accounts, "all_users", lambda: users)
            assert client.post(PATH, json={"kind": "quick"}).json() == {
                "detail": "The demo leak check needs the demo users. Missing: finance_user. Restore them with "
                          "python -m scripts.setup_demo, or use the Access self-test below."}
        archive = next(row for row in store.ready_files() if row["name"].startswith("17"))
        store.remove("admin", archive["id"])
        response = client.post(PATH, json={"kind": "full"})
        assert response.status_code == 409
        assert response.json() == {"detail": "The demo leak check needs all 17 numbered demo files. Missing or "
                                             "renamed: 17. Restore them with python -m scripts.setup_demo, or use "
                                             "the Access self-test below."}
