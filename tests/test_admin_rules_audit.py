import json
import sqlite3
from contextlib import closing

import pytest
from anyio import to_thread
from fastapi.testclient import TestClient

from rightview import access, accounts, answers, search, server, store
from rightview.embeddings import FakeEmbedder
from rightview.models import FakeModel, quote_first
from rightview.server import create_app
from test_access import SETTINGS, USERS
from test_ask_stream import events
from test_my import loaded
from test_search_api import sign_in
from test_store import audit_rows


RELOAD = "/api/admin/rules/reload"
AUDIT = "/api/admin/audit"
CLEAR = "/api/admin/audit/clear"
REFUSAL = {"answer": answers.REFUSAL, "refused": True, "sources": []}


@pytest.fixture
def client(loaded, tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_bytes(SETTINGS.read_bytes())
    with TestClient(create_app(loaded, rules)) as client:
        yield client, rules


def reload_rows():
    return [row for row in audit_rows(store.data_dir()) if row["action"] == "rules_reload"]


def test_new_routes_require_admin_and_csrf(client):
    client, _ = client
    routes = [("post", RELOAD, None), ("get", AUDIT, None),
              ("post", CLEAR, {"up_to_id": 1})]
    for method, path, body in routes:
        response = client.request(method.upper(), path, json=body)
        assert response.status_code == 401
        if path.startswith(AUDIT):
            assert response.headers["Cache-Control"] == "no-store"
    before = audit_rows(store.data_dir())
    for username in ("rohan", "ananya", "meera", "finance_user"):
        sign_in(client, username)
        for method, path, body in routes:
            response = client.request(method.upper(), path, json=body)
            assert response.status_code == 403 and response.json() == {"detail": "Admin role required"}
    sign_in(client, "admin")
    for path, body in ((RELOAD, None), (CLEAR, {"up_to_id": 1})):
        assert client.post(path, json=body, headers={"X-CSRF-Token": ""}).status_code == 403
    assert audit_rows(store.data_dir()) == before


def test_admin_question_routes_refuse_before_work(loaded, monkeypatch):
    from unittest.mock import Mock

    from rightview import search

    embed = Mock(side_effect=AssertionError)
    model = Mock(side_effect=AssertionError)
    monkeypatch.setattr(loaded, "embed_query", embed)
    monkeypatch.setattr(search, "audited_search", Mock(side_effect=AssertionError))
    with TestClient(create_app(loaded, SETTINGS, model)) as client:
        sign_in(client, "admin")
        before = len(audit_rows(store.data_dir()))
        detail = "Admin accounts cannot ask questions. Use your own employee account."
        for path in ("/api/search", "/api/ask", "/api/ask/stream"):
            response = client.post(path, json={"question": "private question"})
            assert (response.status_code, response.json()) == (403, {"detail": detail})
        assert len(audit_rows(store.data_dir())) == before
        embed.assert_not_called()
        model.assert_not_called()


def test_reload_no_change_and_changed_policy(client):
    client, rules = client
    sign_in(client, "admin")
    response = client.post(RELOAD)
    assert (response.status_code, response.json()) == (200, {
        "ok": True, "error": None, "folders": [], "files": []})
    assert json.loads(reload_rows()[-1]["details"]) == {"ok": True, "folders": [], "files": []}
    assert all(reload_rows()[-1][key] is None for key in ("file_id", "folder", "name",
                                                        "fingerprint", "new_folder"))
    status = client.get("/api/admin/status").json()
    assert status["rules_valid"] is True and status["rules_error"] is None

    rules.write_text(SETTINGS.read_text(encoding="utf-8").replace(
        "read: [everyone]", "read: [role:HR]"), encoding="utf-8")
    response = client.post(RELOAD)
    assert response.status_code == 200
    report = response.json()
    assert report["ok"] is True and report["error"] is None
    assert report["folders"] == [{
        "folder": "Policies", "readers_before": sorted(set(USERS) - {"admin"}), "readers_after": ["meera"],
        "adders_before": ["meera"], "adders_after": ["meera"],
    }]
    assert len(report["files"]) == 5
    assert {row["name"][:2] for row in report["files"]} == {"01", "02", "03", "09", "10"}
    assert all(row["readers_before"] == sorted(set(USERS) - {"admin"}) and row["readers_after"] == ["meera"]
               for row in report["files"])
    assert json.loads(reload_rows()[-1]["details"]) == {"ok": True,
                                                        "folders": report["folders"],
                                                        "files": report["files"]}
    sign_in(client, "rohan")
    hits = client.post("/api/search", json={"question": "How many earned leave days do I get per year?"}).json()
    assert all(hit["folder"] != "Policies" for hit in hits["results"])


@pytest.mark.parametrize("bad_rules", ["Policies: [", "Policies: {read: [role:Unknown]}"])
def test_invalid_reload_fails_closed_and_recovers(client, bad_rules, caplog):
    client, rules = client
    sign_in(client, "admin")
    rules.write_text(bad_rules, encoding="utf-8")
    with caplog.at_level("DEBUG"):
        response = client.post(RELOAD)
    assert response.status_code == 200
    report = response.json()
    assert report["ok"] is False and report["error"] and report["folders"] == report["files"] == []
    assert report["error"] not in caplog.text
    assert json.loads(reload_rows()[-1]["details"]) == {"ok": False}
    assert report["error"] not in reload_rows()[-1]["details"]
    status = client.get("/api/admin/status").json()
    assert status["rules_valid"] is False and status["rules_error"] == report["error"]
    for method, path, body in (("get", "/api/admin/access-map", None),
                               ("put", "/api/admin/files/1/override", {"grants": []}),
                               ("delete", "/api/admin/files/1/override", None),
                               ("delete", "/api/admin/files/1", None)):
        response = client.request(method.upper(), path, json=body)
        assert (response.status_code, response.json()) == (409, {
            "detail": "Folder rules are invalid. Reload a valid file first."})
    sign_in(client, "meera")
    assert client.post("/api/search", json={"question": "What is Ananya Rao's net pay for October?"}).json()[
        "results"] == []
    sign_in(client, "admin")
    rules.write_bytes(SETTINGS.read_bytes())
    restored = client.post(RELOAD).json()
    assert restored["ok"] is True and restored["error"] is None
    assert restored["folders"] and restored["files"]
    assert client.get("/api/admin/status").json()["rules_valid"] is True
    assert client.get("/api/admin/access-map").status_code == 200


def test_reload_revokes_streamed_answer(loaded, tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    rules = tmp_path / "rules.yaml"
    original = SETTINGS.read_text(encoding="utf-8")
    rules.write_text(original, encoding="utf-8")
    model = FakeModel(quote_first, fragment_size=1)
    app = create_app(loaded, rules, model)
    with TestClient(app) as asker:
        admin = TestClient(app)
        try:
            sign_in(asker, "rohan")
            sign_in(admin, "admin")
            slip = next(row["id"] for row in store.ready_files() if row["name"].startswith("05"))
            assert slip in {hit["file_id"] for hit in search.search(
                "rohan", "my net pay", loaded, personal=True)}
            changed = []

            async def revoke():
                if not changed:
                    rules.write_text(original.replace("read: [role:HR, user:rohan]",
                                                      "read: [role:HR]"), encoding="utf-8")
                    response = await to_thread.run_sync(admin.post, RELOAD)
                    assert response.status_code == 200 and response.json()["ok"] is True
                    changed.append(True)

            model.before_fragment = revoke
            assert events(asker.post("/api/ask/stream", json={"question": "my net pay"}))[-1] == (
                "final", REFUSAL)
            assert changed
            questions = [row for row in audit_rows(store.data_dir()) if row["action"] == "question"]
            assert questions[-1]["outcome"] == "revoked"
        finally:
            admin.close()


def test_audit_page_filters_parses_and_hides_fingerprint(client):
    client, _ = client
    sign_in(client, "admin")
    question_id = store.begin_question("rohan", "private test question", False)
    sent = [{"file_id": 1, "folder": "Policies", "name": "x.pdf"}]
    store.finish_question(question_id, "answered", sent_files=sent, cited_files=sent,
                          scope_file_count=1, excluded_chunk_count=0, below_floor_count=0)
    policy = next(row["id"] for row in store.ready_files() if row["name"].startswith("01"))
    store.set_override("admin", policy, ["role:HR"])
    expected_ids = [row["id"] for row in reversed(audit_rows(store.data_dir()))]
    ids = []
    before = None
    while True:
        response = client.get(AUDIT, params={"limit": 3, **({"before": before} if before else {})})
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        page = response.json()
        assert set(page) == {"entries", "next_before"}
        ids.extend(row["id"] for row in page["entries"])
        assert all("fingerprint" not in row for row in page["entries"])
        before = page["next_before"]
        if before is None:
            break
    assert ids == expected_ids
    response = client.get(AUDIT, params={"action": "question", "username": "rohan"})
    entry, = response.json()["entries"]
    assert entry["id"] == question_id and entry["personal"] is False
    assert entry["sent_files"] == entry["cited_files"] == sent
    assert set(entry) == {"id", "occurred_at", "username", "action", "file_id", "folder",
                          "name", "new_folder", "question", "personal", "sent_files", "cited_files",
                          "scope_file_count", "excluded_chunk_count", "below_floor_count", "outcome",
                          "details"}
    response = client.get(AUDIT, params={"action": "override_set"})
    entry, = response.json()["entries"]
    assert entry["details"] == {"before": None, "after": ["role:HR"]}
    for params in ({"action": "unknown"}, {"limit": 0}, {"limit": 201}, {"before": 0}):
        response = client.get(AUDIT, params=params)
        assert response.status_code == 422 and response.headers["Cache-Control"] == "no-store"


def test_audit_clear_preserves_unfinished_and_newer_rows(client):
    client, _ = client
    sign_in(client, "admin")
    pending = store.begin_question("rohan", "pending question", False)
    finished = store.begin_question("rohan", "finished question", False)
    store.finish_question(finished, "refused", sent_files=[], cited_files=[],
                          scope_file_count=0, excluded_chunk_count=0, below_floor_count=0)
    newer = store.begin_question("rohan", "newer question", False)
    response = client.post(CLEAR, json={"up_to_id": finished})
    assert (response.status_code, response.json()) == (200, {"deleted": 18})
    assert response.headers["Cache-Control"] == "no-store"
    remaining = {row["id"]: row for row in audit_rows(store.data_dir())}
    assert pending in remaining and newer in remaining
    clear = next(row for row in remaining.values() if row["action"] == "audit_clear")
    assert clear["id"] > finished
    assert json.loads(clear["details"]) == {"up_to_id": finished, "deleted": 18}
    store.finish_question(pending, "refused", sent_files=[], cited_files=[],
                          scope_file_count=0, excluded_chunk_count=0, below_floor_count=0)
    assert client.post(CLEAR, json={"up_to_id": finished}).json() == {"deleted": 1}
    assert newer in {row["id"] for row in audit_rows(store.data_dir())}
    assert len([row for row in audit_rows(store.data_dir()) if row["action"] == "audit_clear"]) == 2
    for body in ({"up_to_id": 0}, {"up_to_id": finished, "extra": True}):
        assert client.post(CLEAR, json=body).status_code == 422


def test_reload_audit_failure_fails_closed(client):
    client, rules = client
    sign_in(client, "admin")
    rules.write_text("Policies: {read: [role:HR]}\n", encoding="utf-8")
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db, db:
        db.execute("""CREATE TRIGGER reject_reload BEFORE INSERT ON audit
                      WHEN NEW.action = 'rules_reload'
                      BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    response = client.post(RELOAD)
    assert (response.status_code, response.json()) == (503, {"detail": "Audit log unavailable"})
    assert client.get("/api/admin/status").json()["rules_valid"] is False
    assert client.get("/api/admin/access-map").status_code == 409
    assert not access.users_snapshot()


@pytest.mark.parametrize("module, operation, fail_on, error", [
    (server, "_access_map", 1, store.StoreError),
    (server, "_access_map", 2, store.StoreError),
    (store, "top_folder_rules", 1, store.StoreError),
    (accounts, "all_users", 1, accounts.AccountsError),
])
def test_reload_dependency_failure_fails_closed_and_recovers(client, monkeypatch, module, operation, fail_on, error):
    client, _ = client
    sign_in(client, "admin")
    assert access.may_read("rohan", "Policies/leave.pdf") and access.may_add("meera", "Policies")
    original = getattr(module, operation)
    calls = 0

    def fail_once():
        nonlocal calls
        calls += 1
        if calls == fail_on:
            raise error("unavailable")
        return original()

    with monkeypatch.context() as patch:
        patch.setattr(module, operation, fail_once)
        response = client.post(RELOAD)
    assert response.status_code == 503
    status = client.get("/api/admin/status").json()
    assert status["rules_valid"] is False and status["rules_error"] == response.json()["detail"]
    assert not access.may_read("rohan", "Policies/leave.pdf") and not access.may_add("meera", "Policies")
    assert json.loads(reload_rows()[-1]["details"]) == {"ok": False}
    assert client.post(RELOAD).json()["ok"] is True
    assert access.may_read("rohan", "Policies/leave.pdf") and access.may_add("meera", "Policies")


def test_audit_failures_are_safe_and_clear_rolls_back(client, monkeypatch):
    client, _ = client
    sign_in(client, "admin")
    before = audit_rows(store.data_dir())
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db, db:
        db.execute("""CREATE TRIGGER reject_clear BEFORE INSERT ON audit
                      WHEN NEW.action = 'audit_clear'
                      BEGIN SELECT RAISE(ABORT, 'private audit failure'); END""")
    response = client.post(CLEAR, json={"up_to_id": before[-1]["id"]})
    assert (response.status_code, response.json()) == (503, {"detail": "Audit log unavailable"})
    assert audit_rows(store.data_dir()) == before

    def unavailable(*args):
        raise store.AuditError("private audit failure")

    monkeypatch.setattr(store, "read_audit", unavailable)
    response = client.get(AUDIT)
    assert (response.status_code, response.json()) == (503, {"detail": "Audit log unavailable"})
    assert "private audit failure" not in response.text


def test_malformed_audit_file_list_returns_503(client):
    client, _ = client
    sign_in(client, "admin")
    row_id = store.begin_question("rohan", "private question", False)
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db, db:
        db.execute("UPDATE audit SET sent_files = '[1]' WHERE id = ?", (row_id,))
    response = client.get(AUDIT, params={"action": "question"})
    assert (response.status_code, response.json()) == (503, {"detail": "Audit log unavailable"})
    assert response.headers["Cache-Control"] == "no-store"


EXPORT = "/api/admin/audit/export"


def test_audit_export_csv_is_admin_only_dated_and_audited(client):
    import csv
    import io
    from datetime import UTC, datetime, timedelta

    client, _ = client
    today = datetime.now(UTC).date()
    params = {"start": str(today - timedelta(days=29)), "end": str(today)}
    assert client.get(EXPORT, params=params).status_code == 401
    sign_in(client, "meera")
    assert client.get(EXPORT, params=params).status_code == 403
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db, db:
        db.execute("""INSERT INTO audit (occurred_at, username, action, folder)
                      VALUES (?, 'meera', 'folder', '=SUM(A1)')""", (datetime.now(UTC).isoformat(),))
        db.execute("""INSERT INTO audit (occurred_at, username, action, folder, name, new_folder)
                      VALUES (?, '@meera', 'move', 'HR', '+evil.pdf', 'Policies')""",
                   ((datetime.now(UTC) - timedelta(days=40)).isoformat(),))
        db.execute("""INSERT INTO audit (occurred_at, username, action, question, personal, outcome)
                      VALUES (?, 'rohan', 'question', '=Asked question text?', 0, 'refused')""",
                   (datetime.now(UTC).isoformat(),))
        db.execute("""INSERT INTO audit (occurred_at, username, action, question, personal, outcome)
                      VALUES (?, 'rohan', 'leak_check', 'Leak check question text?', 0, 'searched')""",
                   (datetime.now(UTC).isoformat(),))
    sign_in(client, "admin")
    before = audit_rows(store.data_dir())
    response = client.get(EXPORT, params=params)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="rightview-audit-{params["start"]}-to-{params["end"]}.csv"')
    assert response.headers["cache-control"] == "no-store"
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["occurred_at", "user", "action", "folder", "file", "question", "details"]
    in_range = [row for row in before if row["occurred_at"][:10] >= params["start"]]
    assert [row[2] for row in rows[1:]] == [row["action"] for row in in_range]
    assert ["'=SUM(A1)", ""] == next(row[3:5] for row in rows if row[2] == "folder")
    # Question text is shown in the Audit table for question rows only, so the export matches that.
    assert next(row for row in rows if row[2] == "question")[5:] == ["'=Asked question text?", '{"outcome":"refused"}']
    assert next(row for row in rows if row[2] == "leak_check")[5] == ""
    assert "Leak check question text" not in response.text and "@meera" not in response.text
    assert all(row[1] != "'@meera" for row in rows)
    export = audit_rows(store.data_dir())[-1]
    assert (export["username"], export["action"]) == ("admin", "export")
    assert json.loads(export["details"]) == {
        **params, "rows": len(rows) - 1, "from": f"{params['start']}T00:00:00+00:00",
        "to": f"{params['end']}T23:59:59.999999+00:00"}

    old = {"start": str(today - timedelta(days=45)), "end": str(today - timedelta(days=35))}
    rows = list(csv.reader(io.StringIO(client.get(EXPORT, params=old).text)))
    assert rows[1:] == [[rows[1][0], "'@meera", "move", "HR -> Policies", "'+evil.pdf", "", ""]]

    count = len(audit_rows(store.data_dir()))
    for bad in ({"start": str(today), "end": str(today - timedelta(days=1))},
                {"start": str(today - timedelta(days=366)), "end": str(today)},
                {"start": "2026-02-30", "end": str(today)}, {"start": str(today)}):
        response = client.get(EXPORT, params=bad)
        assert response.status_code == 422, bad
    assert client.get(EXPORT, params={"start": str(today - timedelta(days=365)), "end": str(today)}).status_code == 200
    assert len(audit_rows(store.data_dir())) == count + 1


def test_audit_export_takes_local_days_as_utc_instants(client):
    import csv
    import io

    client, _ = client
    sign_in(client, "admin")
    # Local calendar days 2026-12-20..21 in India (UTC+05:30) are these UTC instants.
    times = ["2026-12-19T18:29:59.999999+00:00", "2026-12-19T18:30:00+00:00", "2026-12-21T18:29:59.500000+00:00",
             "2026-12-21T18:30:00.000001+00:00"]
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db, db:
        db.execute("DELETE FROM audit")
        for n, moment in enumerate(times):
            db.execute("INSERT INTO audit (occurred_at, username, action, folder) VALUES (?, 'meera', 'folder', ?)",
                       (moment, f"F{n}"))
    params = {"start": "2026-12-19T18:30:00.000Z", "end": "2026-12-21T18:29:59.999Z",
              "label_start": "2026-12-20", "label_end": "2026-12-21"}
    response = client.get(EXPORT, params=params)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="rightview-audit-2026-12-20-to-2026-12-21.csv"'
    rows = list(csv.reader(io.StringIO(response.text)))
    assert [row[3] for row in rows[1:]] == ["F1", "F2"]
    export = json.loads(audit_rows(store.data_dir())[-1]["details"])
    assert export == {"start": "2026-12-20", "end": "2026-12-21", "from": "2026-12-19T18:30:00+00:00",
                      "to": "2026-12-21T18:29:59.999000+00:00", "rows": 2}
    # Without labels the file name uses the UTC dates of the instants.
    response = client.get(EXPORT, params={"start": "2026-12-19T18:30:00+00:00", "end": "2026-12-21T18:29:59Z"})
    assert response.headers["content-disposition"] == 'attachment; filename="rightview-audit-2026-12-19-to-2026-12-21.csv"'
    # A local 366-day range across a daylight-saving change is 366 days and an hour.
    assert client.get(EXPORT, params={"start": "2025-03-01T05:00:00Z", "end": "2026-03-02T04:59:59.999Z"}).status_code == 200
    count = len(audit_rows(store.data_dir()))
    for bad in ({"start": "2026-12-19T18:30:00", "end": "2026-12-21T18:29:59Z"},
                {"start": "2026-12-21T18:30:00Z", "end": "2026-12-19T18:29:59Z"},
                {"start": "2025-12-19T18:30:00Z", "end": "2026-12-21T18:29:59Z"},
                {"start": "2026-12-19T18:30:00Z", "end": "2026-12-21T18:29:59Z", "label_start": "2026-12-20"},
                {**params, "label_start": "2026-12-20\"x"}, {**params, "label_end": "20261221"},
                {**params, "label_start": "2026-12-22"}, {"start": "today", "end": "2026-12-21"},
                {"start": "2026-W51-1", "end": "2026-12-21"}):
        response = client.get(EXPORT, params=bad)
        assert response.status_code == 422, bad
        assert "content-disposition" not in response.headers
    assert len(audit_rows(store.data_dir())) == count


def test_audit_export_failure_returns_503(client, monkeypatch):
    client, _ = client
    sign_in(client, "admin")

    def fail(*args):
        raise store.AuditError(store.AUDIT_FAILURE)

    monkeypatch.setattr(store, "export_audit", fail)
    response = client.get(EXPORT, params={"start": "2026-12-01", "end": "2026-12-02"})
    assert response.status_code == 503 and response.json() == {"detail": store.AUDIT_FAILURE}


@pytest.mark.parametrize("value, expected", [
    ("=SUM(A1)", "'=SUM(A1)"), ("+1", "'+1"), ("-1", "'-1"), ("@x", "'@x"),
    ("\t=cmd", "'\t=cmd"), ("\tplain", "'\tplain"), ("\r=cmd", "'\r=cmd"), ("\rplain", "'\rplain"),
    (" =cmd", "' =cmd"), (" +1", "' +1"), (" -1", "' -1"), ("  @x", "'  @x"),
    ("\n=cmd", "'\n=cmd"), ("\nplain", "'\nplain"), ("\u00a0=cmd", "'\u00a0=cmd"), ("\u00a0plain", "'\u00a0plain"),
    ("\uff1dSUM(A1)", "'\uff1dSUM(A1)"), ("\uff0b1", "'\uff0b1"), ("\uff0d1", "'\uff0d1"), ("\uff20x", "'\uff20x"),
    (" \uff1dcmd", "' \uff1dcmd"), ("\u3000=cmd", "'\u3000=cmd"),
    ("plain", "plain"), (" plain", " plain"), ("a=b", "a=b"), ("", ""), (None, ""), (3, "3"),
])
def test_csv_cells_that_a_spreadsheet_could_run_get_a_quote(value, expected):
    from rightview.server import _csv_cell
    assert _csv_cell(value) == expected
