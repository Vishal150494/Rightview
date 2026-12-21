"""Access map from real data (D87): employees never learn names or counts of folders they cannot read."""
import pytest
from fastapi.testclient import TestClient

from rightview import access, pipeline, server, store
from test_access import SETTINGS
from test_documents import text_pdf
from test_my import loaded  # noqa: F401  (fixture)
from test_search_api import sign_in

PATH = "/api/me/access-map"


@pytest.fixture
def client(loaded):  # noqa: F811
    with TestClient(server.create_app(loaded, SETTINGS)) as client:
        yield client


def readable_counts(user):
    tops, subs = {}, {}
    for row in store.ready_files():
        if access.may_read(user, f"{row['folder']}/{row['name']}", row["override"]):
            parts = row["folder"].split("/")
            tops[parts[0]] = tops.get(parts[0], 0) + 1
            if len(parts) > 1:
                key = "/".join(parts[:2])
                subs[key] = subs.get(key, 0) + 1
    return tops, subs


@pytest.mark.parametrize("user, expected", [
    ("rohan", {"HR": 2, "Policies": 5}),
    ("ananya", {"HR": 2, "Policies": 5}),
    ("finance_user", {"Finance": 4, "Policies": 5}),
    ("meera", {"HR": 7, "Policies": 5}),
])
def test_employees_see_only_folders_they_can_read(client, user, expected):
    sign_in(client, user)
    response = client.get(PATH)
    assert response.status_code == 200
    body = response.json()
    assert body["admin"] is False
    tops, subs = readable_counts(user)
    assert {folder["folder"]: folder["files"] for folder in body["lit"]} == tops == expected
    assert {sub["folder"]: sub["files"] for folder in body["lit"] for sub in folder["subfolders"]} == subs
    assert all(folder["readers"] is None for folder in body["lit"])
    assert "locked" not in body
    every_folder = {row["folder"] for row in store.access_files()} | set(access.rule_folders())
    unreadable = {path for path in every_folder
                  if not any(access.may_read(user, f"{row['folder']}/{row['name']}", row["override"])
                             for row in store.ready_files()
                             if row["folder"] == path or row["folder"].startswith(path + "/"))}
    for path in unreadable:
        name = path.split("/")[-1]
        if not any(name in readable for readable in tops.keys() | subs.keys()):
            assert name not in response.text, (user, path)
    assert "Archive" not in response.text


def test_rohan_sees_no_reviews_or_finance(client):
    sign_in(client, "rohan")
    body = client.get(PATH).json()
    assert [folder["folder"] for folder in body["lit"]] == ["HR", "Policies"]
    assert body["lit"][0]["subfolders"] == [{"folder": "HR/Payslips", "files": 2, "readers": None}]
    text = client.get(PATH).text
    for hidden in ("Finance", "Reviews", "Compensation", "Ananya", "Archive"):
        assert hidden not in text


def test_admin_sees_every_folder_with_readers(client, loaded):  # noqa: F811
    store.create_folder("meera", "HR/Empty")
    sign_in(client, "admin")
    body = client.get(PATH).json()
    assert body["admin"] is True
    folders = {folder["folder"]: folder for folder in body["lit"]}
    assert list(folders) == ["Archive", "Finance", "HR", "Policies"]
    assert {name: folder["files"] for name, folder in folders.items()} == {
        "Archive": 1, "Finance": 4, "HR": 7, "Policies": 5}
    assert folders["Archive"]["readers"] == []
    assert folders["Finance"]["readers"] == ["finance_user"]
    assert folders["Policies"]["readers"] == ["ananya", "finance_user", "meera", "rohan"]
    subs = {sub["folder"]: sub for sub in folders["HR"]["subfolders"]}
    assert set(subs) == {"HR/Compensation", "HR/Empty", "HR/Payslips", "HR/Reviews"}
    assert subs["HR/Empty"]["files"] == 0 and subs["HR/Payslips"]["files"] == 4
    assert subs["HR/Payslips"]["readers"] == ["meera"]


def test_a_new_readable_file_lights_its_folder(client, loaded):  # noqa: F811
    sign_in(client, "rohan")
    assert "Projects" not in client.get(PATH).text
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "Projects", "readers": ["rohan"], "adders": []}).status_code == 201
    sign_in(client, "rohan")
    assert "Projects" not in client.get(PATH).text  # empty folders are not lit
    pipeline.add("meera", "Projects", "Plan.pdf", text_pdf(["Project plan."]), loaded)
    lit = {folder["folder"]: folder["files"] for folder in client.get(PATH).json()["lit"]}
    assert lit["Projects"] == 1
    sign_in(client, "ananya")
    assert "Projects" not in client.get(PATH).text


def test_login_required(client):
    assert client.get(PATH).status_code == 401
