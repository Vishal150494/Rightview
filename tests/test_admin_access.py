import json
import re

import pytest
from fastapi.testclient import TestClient

from rightview import access, accounts, pipeline, store
from rightview.server import create_app
from test_access import ADD, READ, SETTINGS, USERS
from test_documents import text_pdf
from test_my import loaded
from test_search_api import sign_in
from test_store import audit_rows
from scripts.setup_demo import DEMO_USERS


MAP = "/api/admin/access-map"
FULL_NAMES = {name: full_name for name, _, _, full_name in DEMO_USERS}
QUESTION = "How many earned leave days do I get per year?"


@pytest.fixture
def client(loaded):
    with TestClient(create_app(loaded, SETTINGS)) as client:
        yield client


def file_id(number):
    return next(row["id"] for row in store.ready_files() if row["name"].startswith(f"{number:02}"))


def file_entry(client, number):
    return next(row for row in client.get(MAP).json()["files"] if row["name"].startswith(f"{number:02}"))


def search_ids(client, question):
    response = client.post("/api/search", json={"question": question})
    assert response.status_code == 200
    return {hit["file_id"] for hit in response.json()["results"]}


def test_access_map_contract_and_reference_readers(client):
    sign_in(client, "admin")
    response = client.get(MAP)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"users", "folders", "files"}
    assert body["users"] == [
        {"username": name, "roles": USERS[name]["roles"],
         "employee_folder": USERS[name]["employee_folder"], "full_name": FULL_NAMES[name]}
        for name in sorted(USERS)
    ]
    assert [row["folder"] for row in body["folders"]] == sorted(row["folder"] for row in body["folders"])
    folders = {row["folder"]: row for row in body["folders"]}
    assert {"HR", "HR/Payslips", "HR/Payslips/Rohan", "HR/Payslips/Ananya",
            "HR/Reviews", "Policies", "Finance", "Finance/Contracts", "Finance/Invoices"} <= folders.keys()
    assert folders["HR/Payslips"]["read_from"] == "HR"
    assert folders["HR/Payslips"]["read_grants"] == ["role:HR"]
    assert folders["HR/Payslips"]["add_from"] == "HR"
    for folder, readers in folders.items():
        assert set(readers) == {"folder", "read_from", "read_grants", "readers",
                                "add_from", "add_grants", "adders", "created_by"}
        assert readers["created_by"] is None
        if folder + "/" in ADD:
            assert set(readers["adders"]) == ADD[folder + "/"]
    assert len(body["files"]) == 17
    assert all("admin" not in row["readers"] for row in body["files"])
    assert all("admin" not in row["readers"] and "admin" not in row["adders"] for row in body["folders"])
    for row in body["files"]:
        assert set(row) == {"file_id", "folder", "name", "status", "override", "readers"}
        assert row["status"] == "ready" and row["override"] is None
        assert set(row["readers"]) == READ[f"{row['folder']}/{row['name']}"]
    for forbidden in ("fingerprint", "storage_name", "chunk_count", "error", "text"):
        assert not re.search(rf'"{forbidden}"\s*:', response.text)
    assert "FICTIONAL TEST DOCUMENT" not in response.text


def test_admin_routes_require_session_role_and_csrf(client):
    policy = file_id(1)
    paths = [("get", MAP, None),
             ("put", f"/api/admin/files/{policy}/override", {"grants": []}),
             ("delete", f"/api/admin/files/{policy}/override", None),
             ("delete", f"/api/admin/files/{policy}", None)]
    for method, path, body in paths:
        assert client.request(method.upper(), path, json=body).status_code == 401
    before = audit_rows(store.data_dir())
    for username in ("rohan", "ananya", "meera", "finance_user"):
        sign_in(client, username)
        for method, path, body in paths:
            response = client.request(method.upper(), path, json=body)
            assert response.status_code == 403 and response.json() == {"detail": "Admin role required"}
    sign_in(client, "admin")
    for method, path, body in paths[1:]:
        response = client.request(method.upper(), path, json=body, headers={"X-CSRF-Token": ""})
        assert response.status_code == 403
    assert audit_rows(store.data_dir()) == before
    assert store.file_record(policy)["status"] == "ready"


def test_override_routes_change_search_and_audit(client):
    policy = file_id(1)
    sign_in(client, "rohan")
    assert policy in search_ids(client, QUESTION)
    sign_in(client, "admin")
    path = f"/api/admin/files/{policy}/override"
    response = client.put(path, json={"grants": ["role:Management"]})
    assert response.status_code == 200
    assert response.json() == {**file_entry(client, 1), "override": ["role:Management"], "readers": []}
    sign_in(client, "rohan")
    assert policy not in search_ids(client, QUESTION)
    sign_in(client, "admin")
    response = client.delete(path)
    assert response.status_code == 200
    assert response.json()["override"] is None
    assert set(response.json()["readers"]) == set(USERS) - {"admin"}
    sign_in(client, "rohan")
    assert policy in search_ids(client, QUESTION)
    actions = [row for row in audit_rows(store.data_dir()) if row["action"].startswith("override_")]
    assert [row["action"] for row in actions] == ["override_set", "override_remove"]
    assert json.loads(actions[0]["details"]) == {"before": None, "after": ["role:Management"]}
    assert json.loads(actions[1]["details"]) == {"before": ["role:Management"]}


@pytest.mark.parametrize("grants,detail", [
    (["role:Unknown"], "role:Unknown"),
    (["user:ananya"], "user:ananya"),
    (["role:HR", "role:HR"], "role:HR"),
])
def test_override_validation_and_missing_files(client, grants, detail):
    sign_in(client, "admin")
    slip = file_id(5)
    path = f"/api/admin/files/{slip}/override"
    before = audit_rows(store.data_dir())
    response = client.put(path, json={"grants": grants})
    assert response.status_code == 422 and detail in response.json()["detail"]
    for body in ({"grants": "everyone"}, {"grants": [], "extra": True}):
        assert client.put(path, json=body).status_code == 422
    assert audit_rows(store.data_dir()) == before
    missing = max(row["id"] for row in store.ready_files()) + 1
    assert client.put(f"/api/admin/files/{missing}/override", json={"grants": []}).json() == {
        "detail": "File not found"}
    assert client.delete(f"/api/admin/files/{missing}/override").status_code == 404
    assert client.delete(f"/api/admin/files/{missing}").status_code == 404
    assert client.delete(path).json() == {"detail": "No override"}
    assert audit_rows(store.data_dir()) == before


def test_admin_remove_ready_and_missing_status(client):
    review = file_id(6)
    sign_in(client, "meera")
    assert review in search_ids(client, "performance review")
    sign_in(client, "admin")
    response = client.delete(f"/api/admin/files/{review}")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})
    assert all(row["file_id"] != review for row in client.get(MAP).json()["files"])
    sign_in(client, "meera")
    assert review not in search_ids(client, "performance review")
    sign_in(client, "admin")
    missing = file_id(5)
    store.mark_missing(missing)
    assert client.delete(f"/api/admin/files/{missing}").status_code == 200
    assert all(row["file_id"] != missing for row in client.get(MAP).json()["files"])
    rows = [row for row in audit_rows(store.data_dir()) if row["action"] == "remove"]
    assert [row["file_id"] for row in rows] == [review, missing]


def test_unmapped_folder_override(client, loaded, tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_text("Unmapped: {add: [role:HR]}\n", encoding="utf-8")
    access.load_rules(rules, accounts.all_users())
    file = pipeline.add("meera", "Unmapped", "x.pdf", text_pdf(["unmappedcode"]), loaded)
    access.load_rules(SETTINGS, accounts.all_users())
    sign_in(client, "admin")
    body = client.get(MAP).json()
    folder = next(row for row in body["folders"] if row["folder"] == "Unmapped")
    assert folder["read_from"] is None and folder["readers"] == []
    assert next(row for row in body["files"] if row["file_id"] == file)["readers"] == []
    response = client.put(f"/api/admin/files/{file}/override", json={"grants": ["user:rohan"]})
    assert response.status_code == 200 and response.json()["readers"] == ["rohan"]
    sign_in(client, "rohan")
    assert file in search_ids(client, "unmappedcode")
    sign_in(client, "meera")
    assert file not in search_ids(client, "unmappedcode")


def test_catalog_errors_are_safe(client, monkeypatch):
    sign_in(client, "admin")
    private_error = "private catalog detail"

    def unavailable(*args):
        raise store.StoreError(private_error)

    monkeypatch.setattr(store, "access_files", unavailable)
    response = client.get(MAP)
    assert (response.status_code, response.json()) == (503, {"detail": "Catalog unavailable"})
    monkeypatch.setattr(store, "set_override", unavailable)
    response = client.put(f"/api/admin/files/{file_id(1)}/override", json={"grants": []})
    assert (response.status_code, response.json()) == (503, {"detail": "Catalog unavailable"})
    assert private_error not in response.text
