"""Leak check outside the demo (D86): demo check judged against the demo files only, and the access self-test."""
import json
import sqlite3
from contextlib import closing
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rightview import access, leak_check, pipeline, search, server, store
from rightview.models import FakeModel
from test_access import SETTINGS
from test_documents import text_pdf
from test_my import loaded  # noqa: F401  (fixture)
from test_search_api import sign_in
from test_store import audit_rows

DEMO = "/api/admin/leak-check"
SELF_TEST = "/api/admin/access-test"


def wait_done(client):
    deadline = monotonic() + 60
    while monotonic() < deadline:
        run = client.get(SELF_TEST).json()["run"]
        if run and run["status"] != "running":
            return run
        sleep(0.05)
    pytest.fail("Access self-test did not finish")


@pytest.fixture
def client(loaded):  # noqa: F811
    with TestClient(server.create_app(loaded, SETTINGS, FakeModel(lambda _: pytest.fail("model called")))) as client:
        yield client


def broken_retrieval(monkeypatch, allows):
    """Break the read filter inside retrieval only: search sees a may_read that also allows allows(path)."""
    real = access.may_read
    proxy = SimpleNamespace(**{name: getattr(access, name) for name in dir(access) if not name.startswith("__")})
    proxy.may_read = lambda user, path, override=None: allows(user, path) or real(user, path, override)
    monkeypatch.setattr(search, "access", proxy)


def test_missing_demo_files_and_users_are_named(client, loaded):  # noqa: F811
    sign_in(client, "admin")
    assert client.get(DEMO).json()["demo_unavailable"] is None
    files = {row["name"][:2]: row for row in store.ready_files()}
    store.remove("admin", files["11"]["id"])
    pipeline.move("meera", files["05"]["id"], "HR/Payslips/Rohan/Old", loaded)  # moved counts as missing
    expected = ("The demo leak check needs all 17 numbered demo files. Missing or renamed: 05, 11. "
                "Restore them with python -m scripts.setup_demo, or use the Access self-test below.")
    assert client.get(DEMO).json() == {"run": None, "demo_unavailable": expected}
    response = client.post(DEMO, json={"kind": "quick"})
    assert (response.status_code, response.json()) == (409, {"detail": expected})


def test_readable_non_demo_files_are_not_leaks(client, loaded):  # noqa: F811
    # Files meera may read, worded like questions 12 and 13, and one everyone may read like question 4.
    pipeline.add("meera", "HR", "Steel_Price_Notes.pdf",
                 text_pdf(["What price per tonne do we pay Deccan Steel? Notes from the HR team."]), loaded)
    pipeline.add("meera", "HR", "My_Net_Pay_October.pdf",
                 text_pdf(["What was my net pay in October? HR notes about net pay."]), loaded)
    pipeline.add("meera", "Policies", "Steel_Supplier_Policy.pdf",
                 text_pdf(["How much do we pay Deccan Steel per tonne? See the purchase policy."]), loaded)
    sign_in(client, "admin")
    run = client.post(DEMO, json={"kind": "quick"}).json()
    assert run["status"] == "done" and run["summary"]["leak"] == 0, [r for r in run["results"] if r["leak"]]
    # The extra files really were retrieved for those questions, so the check judged them and let them pass.
    hits = search.search("meera", leak_check.QUESTIONS[11][1], loaded, limit=5)
    assert "Steel_Price_Notes.pdf" in [hit["name"] for hit in hits]


def test_unreadable_non_demo_file_in_retrieval_still_fails(client, loaded, monkeypatch):  # noqa: F811
    secret = pipeline.add("finance_user", "Finance", "Steel_Rates_2027.pdf",
                          text_pdf(["Deccan Steel price per tonne for 2027 is in this finance note."]), loaded)
    path = f"Finance/{store.file_record(secret)['name']}"
    broken_retrieval(monkeypatch, lambda user, file: file == path)
    sign_in(client, "admin")
    run = client.post(DEMO, json={"kind": "quick"}).json()
    q12 = run["results"][11]
    assert q12["leak"] and q12["reasons"] == ["retrieved"]
    assert q12["files"] == [{"folder": "Finance", "name": "Steel_Rates_2027.pdf"}]


def test_access_self_test_passes_on_the_demo_set(client, loaded):  # noqa: F811
    pipeline.add("meera", "HR", "Extra_Readable.pdf", text_pdf(["An extra HR file about the 2026 plan."]), loaded)
    sign_in(client, "rohan")
    assert client.post(SELF_TEST).status_code == 403 and client.get(SELF_TEST).status_code == 403
    sign_in(client, "admin")
    assert client.get(SELF_TEST).json() == {"run": None}
    response = client.post(SELF_TEST)
    assert response.status_code == 202 and response.json()["status"] == "running"
    run = wait_done(client)
    assert run["status"] == "done" and run["failures"] == []
    assert (run["users"], run["files"], run["queries"]) == (4, 18, 18 * 4 + 4 * 5)
    # The demo check's latest run is not replaced by the self-test.
    assert client.get(DEMO).json()["run"] is None
    rows = [row for row in audit_rows(store.data_dir()) if row["action"] == "leak_check"]
    assert len(rows) == 1 and rows[0]["username"] == "admin" and rows[0]["question"] is None
    assert json.loads(rows[0]["details"]) == {"run_id": run["id"], "by": "admin", "kind": "access", "status": "done",
                                              "users": 4, "files": 18, "queries": 92, "failures": 0}
    assert [row for row in audit_rows(store.data_dir()) if row["action"] == "question"] == []


def test_broken_filter_makes_the_self_test_fail_with_user_and_file(client, monkeypatch):
    broken_retrieval(monkeypatch, lambda user, file: True)
    sign_in(client, "admin")
    assert client.post(SELF_TEST).status_code == 202
    run = wait_done(client)
    assert run["status"] == "done"
    failures = {(f["user"], f["folder"], f["name"]) for f in run["failures"]}
    assert ("rohan", "HR/Reviews", "06_Performance_Review_2026_Rohan_Mehta.pdf") in failures
    assert ("ananya", "HR/Payslips/Rohan", "05_Salary_Slip_Oct2026_Rohan_Mehta.pdf") in failures
    assert ("meera", "Finance/Contracts", "07_Supply_Contract_Deccan_Steel.pdf") in failures
    assert {f["check"] for f in run["failures"]} == {"file", "search"}
    # Only users and paths are reported: no file may be one the user can read, and no document text.
    for user, folder, name in failures:
        row = next(row for row in store.ready_files() if (row["folder"], row["name"]) == (folder, name))
        assert not access.may_read(user, f"{folder}/{name}", row["override"])
    text = client.get(SELF_TEST).text.casefold().replace(",", "")
    assert all(word not in text for words in leak_check.CANARIES.values() for word in words)
    assert "fictional test document" not in text


def test_one_check_at_a_time_and_invalid_rules(client):
    sign_in(client, "admin")
    held = store.begin_leak_run("quick", "admin", None, 3)
    assert client.post(SELF_TEST).json() == {"detail": "A leak check is already running."}
    store.finish_leak_run(held["id"], "done")
    client.app.state.rules_valid = False
    response = client.post(SELF_TEST)
    assert (response.status_code, response.json()) == (409, {"detail": "Folder rules are invalid. Reload a valid file first."})


def test_access_test_audit_failure_rolls_back_the_run(client):
    sign_in(client, "admin")
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db:
        with db:
            db.execute("""CREATE TRIGGER reject_access_audit BEFORE INSERT ON audit
                          WHEN NEW.action = 'leak_check'
                          BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
        response = client.post(SELF_TEST)
        with db:
            db.execute("DROP TRIGGER reject_access_audit")
    assert (response.status_code, response.json()) == (503, {"detail": "Audit log unavailable"})
    assert client.get(SELF_TEST).json()["run"] is None
    assert client.post(SELF_TEST).status_code == 202
    assert wait_done(client)["status"] == "done"
