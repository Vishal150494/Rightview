"""Top-level folders created in the app with their own readers (D82)."""
import json

import pytest
from fastapi.testclient import TestClient

from rightview import access, index, pipeline, store
from rightview.models import FakeModel, quote_first
from rightview.server import create_app
from test_access import SETTINGS
from test_documents import text_pdf
from test_my import loaded
from test_search_api import ask, sign_in
from test_upload_api import audience, upload


CANARY = "Saffron lighthouse budget is 7,31,904 rupees"
QUESTION = "What is the saffron lighthouse budget?"
PDF = text_pdf([CANARY + "."])


@pytest.fixture
def app_client(loaded, tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_bytes(SETTINGS.read_bytes())
    model = FakeModel(quote_first)
    with TestClient(create_app(loaded, rules, model)) as client:
        yield client, model, rules


def create(client, folder, **fields):
    return client.post("/api/folders", json={"folder": folder, **fields})


def edit(client, folder, readers, adders=(), everyone=False):
    return client.patch(f"/api/folders/{folder}",
                        json={"readers": list(readers), "everyone": everyone, "adders": list(adders)})


def project_file(client):
    sign_in(client, "meera")
    response = create(client, "Projects", readers=["rohan"], adders=[])
    assert response.status_code == 201
    response = upload(client, folder="Projects", name="lighthouse.pdf", data=PDF)
    assert response.status_code == 201
    return response.json()["file_id"]


def sees(client, model, user, file_id):
    """What one user gets from search, answers and citations for the project file."""
    sign_in(client, user)
    hits = [hit for hit in ask(client, QUESTION)["results"] if hit["file_id"] == file_id]
    calls = len(model.calls)
    result = client.post("/api/ask", json={"question": QUESTION}).json()
    sent = any(CANARY in str(call) for call in model.calls[calls:])
    cited = any(source["file_id"] == file_id for source in result["sources"])
    return {"search": bool(hits), "excerpt": sent, "cited": cited, "answer": CANARY[:20] in result["answer"]}


NOTHING = {"search": False, "excerpt": False, "cited": False, "answer": False}
EVERYTHING = {"search": True, "excerpt": True, "cited": True, "answer": True}


def test_readers_see_the_folder_and_nobody_else_does(app_client):
    client, model, _ = app_client
    file_id = project_file(client)
    audit = store.read_audit(action="folder")[0][0]
    assert (audit["username"], audit["folder"]) == ("meera", "Projects")
    assert audit["details"] == {"readers": ["meera", "rohan"], "everyone": False, "adders": ["meera"]}
    assert sees(client, model, "rohan", file_id) == EVERYTHING
    assert sees(client, model, "meera", file_id) == EVERYTHING
    for user in ("ananya", "finance_user"):
        assert sees(client, model, user, file_id) == NOTHING
    assert all(not access.may_read(user, "Projects/lighthouse.pdf") for user in ("ananya", "finance_user", "admin"))
    sign_in(client, "admin")
    folders = {row["folder"]: row for row in client.get("/api/admin/access-map").json()["folders"]}
    assert folders["Projects"]["created_by"] == "meera"
    assert folders["Projects"]["read_grants"] == ["user:meera", "user:rohan"]
    assert folders["Projects"]["readers"] == ["meera", "rohan"]
    assert folders["Projects"]["adders"] == ["meera"]
    assert folders["HR"]["created_by"] is None


def test_editing_readers_applies_to_the_next_question_without_reindexing(app_client, monkeypatch):
    client, model, _ = app_client
    file_id = project_file(client)
    assert sees(client, model, "rohan", file_id) == EVERYTHING
    record = dict(store.file_record(file_id))

    def no_reindex(*args, **kwargs):
        pytest.fail("Changing readers must not re-index files")

    for name in ("add", "replace", "move", "delete", "index_file"):
        monkeypatch.setattr(pipeline, name, no_reindex)
    for name in ("add_chunks", "delete_file"):
        monkeypatch.setattr(index, name, no_reindex)
    sign_in(client, "meera")
    response = edit(client, "Projects", ["ananya"])
    assert response.status_code == 200
    assert response.json() == {"folder": "Projects", "created_by": "meera", "readers": ["ananya", "meera"],
                               "everyone": False, "adders": ["meera"]}
    assert sees(client, model, "rohan", file_id) == NOTHING
    assert sees(client, model, "ananya", file_id) == EVERYTHING
    assert dict(store.file_record(file_id)) == record
    audit = store.read_audit(action="folder")[0][0]
    assert audit["details"]["before"] == {"readers": ["meera", "rohan"], "everyone": False, "adders": ["meera"]}
    sign_in(client, "meera")
    assert edit(client, "Projects", [], everyone=True).status_code == 200
    for user in ("rohan", "ananya", "finance_user"):
        assert sees(client, model, user, file_id) == EVERYTHING
    assert not access.may_read("admin", "Projects/lighthouse.pdf")


def test_rules_reload_and_restart_keep_app_folders(app_client, loaded):
    client, model, rules = app_client
    file_id = project_file(client)
    sign_in(client, "admin")
    assert client.post("/api/admin/rules/reload").json()["ok"]
    assert sees(client, model, "rohan", file_id) == EVERYTHING
    assert sees(client, model, "ananya", file_id) == NOTHING
    client.__exit__(None, None, None)
    with TestClient(create_app(loaded, rules, model)) as again:
        assert sees(again, model, "rohan", file_id) == EVERYTHING
        assert sees(again, model, "ananya", file_id) == NOTHING


@pytest.mark.parametrize("folder", ["HR", "hr", "Hr", "hR", "Policies", "POLICIES", "finance", "Finance",
                                    "Archive", "archive", "\uff28\uff32"])
def test_existing_top_level_names_conflict(app_client, folder):
    client, _, _ = app_client
    sign_in(client, "meera")
    before = (store.top_folder_rules(), access.rule_folders(), store.read_audit(action="folder")[0])
    response = create(client, folder, readers=["rohan"])
    assert response.status_code == 409
    assert response.json() == {"code": "exists", "detail": "That folder already exists."}
    assert (store.top_folder_rules(), access.rule_folders(), store.read_audit(action="folder")[0]) == before


@pytest.mark.parametrize("folder", ["HR/../X", " hr", "hr ", "HR/", "/HR", "HR/New", "Policies/Shared",
                                    "Finance/Mine", "..", "a:b"])
def test_paths_inside_or_around_rule_folders_cannot_get_readers(app_client, folder):
    client, _, _ = app_client
    for user in ("meera", "finance_user"):
        sign_in(client, user)
        before = (store.top_folder_rules(), access.rule_folders())
        response = create(client, folder, readers=["rohan"], adders=[])
        assert response.status_code == 422
        assert (store.top_folder_rules(), access.rule_folders()) == before
    assert not access.may_read("rohan", "HR/New/x.pdf") and not access.may_read("rohan", "HR/x.pdf")


def test_catalog_rules_never_override_the_rules_file(loaded):
    rows = [{"path": path, "created_by": "meera", "readers": ["rohan"], "everyone": False, "adders": ["rohan"]}
            for path in ("HR", "hr", "HR/Reviews", "Finance", "FINANCE", "Policies", "HR/Payslips/Ananya")]
    before = {path: (access.rule_for(path, "read"), access.rule_for(path, "add"))
              for path in ("HR", "HR/Reviews", "Finance", "Policies", "HR/Payslips/Ananya")}
    access.set_catalog_rules(rows)
    after = {path: (access.rule_for(path, "read"), access.rule_for(path, "add")) for path in before}
    assert after == before
    for path in ("HR/x.pdf", "hr/x.pdf", "HR/Reviews/x.pdf", "Finance/x.pdf", "FINANCE/x.pdf",
                 "HR/Payslips/Ananya/x.pdf"):
        assert not access.may_read("rohan", path)
        assert not access.may_add("rohan", path.rpartition("/")[0])
    assert access.created_by("hr") is None and access.created_by("HR") is None


def test_create_validation_and_permissions(app_client):
    client, _, _ = app_client
    for user, status in (("rohan", 403), ("ananya", 403), ("admin", 403)):
        sign_in(client, user)
        assert create(client, "Projects", readers=[]).status_code == status
    sign_in(client, "meera")
    for fields in ({"readers": ["nobody"]}, {"readers": ["admin"]}, {"adders": ["rohan"]},
                   {"adders": ["admin"]}, {"readers": ["rohan", "rohan"]}, {"everyone": "yes"},
                   {"readers": "rohan"}):
        assert create(client, "Projects", **fields).status_code == 422
    for fields in ({"readers": ["rohan"]}, {"everyone": False}, {"adders": []}):
        assert create(client, "HR/Projects", **fields).status_code == 422
    assert store.top_folder_rules() == []
    response = create(client, "Projects", readers=["rohan"], adders=["finance_user"])
    assert response.status_code == 201
    body = response.json()
    assert body["folder"] == "Projects" and body["created"] and body["can_edit_access"]
    # Adders read too (D82): finance_user is on the read list.
    assert body["readers"] == ["finance_user", "meera", "rohan"] and body["everyone"] is False
    assert create(client, "projects", readers=[]).status_code == 409
    sign_in(client, "finance_user")
    assert create(client, "PROJECTS", readers=[]).status_code == 409
    listed = {row["folder"]: row for row in client.get("/api/upload/folders").json()}
    assert listed["Projects"]["can_edit_access"] is False
    assert audience(client, "Projects/Sub").json()["usernames"] == ["finance_user", "meera", "rohan"]
    assert create(client, "Projects/Sub").status_code == 201
    assert edit(client, "Projects", ["finance_user"]).status_code == 404
    assert client.get("/api/upload/folder-access", params={"folder": "Projects"}).status_code == 404
    sign_in(client, "rohan")
    assert edit(client, "Projects", []).status_code == 404
    assert client.get("/api/upload/people").status_code == 403
    sign_in(client, "meera")
    people = client.get("/api/upload/people").json()
    assert [row["username"] for row in people] == ["ananya", "finance_user", "meera", "rohan"]
    assert {row["username"]: row["can_add"] for row in people} == {
        "ananya": False, "finance_user": True, "meera": True, "rohan": False}
    assert edit(client, "HR", []).status_code == 404
    assert edit(client, "Missing", []).status_code == 404
    assert edit(client, "Projects", ["admin"]).status_code == 422
    sign_in(client, "admin")
    assert edit(client, "Projects", ["ananya"]).status_code == 200
    assert store.top_folder_rules()[0]["readers"] == ["ananya", "meera"]
    assert store.top_folder_rules()[0]["adders"] == ["meera"]
    assert json.loads(json.dumps(client.get("/api/upload/folder-access", params={"folder": "Projects"}).json()))["created_by"] == "meera"
    del client.headers["X-CSRF-Token"]
    assert edit(client, "Projects", []).status_code == 403


def test_leak_check_is_unaffected(app_client):
    client, _, _ = app_client
    project_file(client)
    sign_in(client, "admin")
    run = client.post("/api/admin/leak-check", json={"kind": "quick"}).json()
    assert run["summary"] == {"pass": 26, "leak": 0, "right": None, "wrong": None}


def test_audience_and_folder_access_reveal_nothing_about_folders_you_cannot_use(app_client):
    client, _, _ = app_client
    sign_in(client, "meera")
    assert create(client, "Legal", readers=["rohan"], adders=[]).status_code == 201
    for user in ("ananya", "finance_user", "rohan"):
        sign_in(client, user)
        answers = {}
        for folder in ("Legal", "Legal/Contracts", "Nowhere", "Nowhere/Deeper"):
            response = audience(client, folder)
            answers[folder] = (response.status_code, response.json())
        assert all(value == (403, {"detail": "Adding files to this folder is not allowed"})
                   for value in answers.values()), (user, answers)
        access_answers = [client.get("/api/upload/folder-access", params={"folder": folder})
                          for folder in ("Legal", "Nowhere", "HR")]
        assert all(response.status_code == 404 and response.json() == {"detail": "Folder not found"}
                   for response in access_answers), user
        assert edit(client, "Legal", ["ananya"]).json() == {"detail": "Folder not found"}
    # The creator and the admin still get both answers; uploaders get the audience of folders they may add to.
    sign_in(client, "meera")
    assert audience(client, "Legal").json()["usernames"] == ["meera", "rohan"]
    assert audience(client, "HR/Reviews/New").status_code == 200
    assert client.get("/api/upload/folder-access", params={"folder": "Legal"}).json()["readers"] == ["meera", "rohan"]
    sign_in(client, "finance_user")
    assert audience(client, "Finance/New").json()["can_add"] is True
    sign_in(client, "admin")
    assert client.get("/api/upload/folder-access", params={"folder": "Legal"}).status_code == 200


@pytest.mark.parametrize("folder", ["PoIicies", "Po1icies", "F1nance", "H R", "HR-", "(HR)", "P\u00f3licies"])
def test_names_that_read_like_an_existing_folder_conflict(app_client, folder):
    client, _, _ = app_client
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": folder, "readers": []}).status_code == 409
