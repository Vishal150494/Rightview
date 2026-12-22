"""Adding files never lets anyone read files they may not read (D20, D80, D82 fix-up, Dec 22).

Verifier repro: meera created a top-level folder with readers [] and adders [finance_user];
finance_user moved meera's file into Finance/Reports and then read it through /api/ask.
"""
import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from rightview import access, store
from rightview.models import FakeModel, quote_first
from rightview.server import create_app
from test_access import SETTINGS
from test_documents import text_pdf
from test_my import loaded  # noqa: F401
from test_search_api import ask, sign_in
from test_upload_api import move, replace, upload


SECRET = "Zephyr quokka marmalade protocol 7731"
PDF = text_pdf([f"The settlement code is {SECRET} for the Mumbai case."])
OTHER = text_pdf(["A different document about canteen menus."])


@pytest.fixture
def app(loaded, tmp_path):  # noqa: F811
    rules = tmp_path / "rules.yaml"
    rules.write_bytes(SETTINGS.read_bytes())
    with TestClient(create_app(loaded, rules, FakeModel(quote_first))) as client:
        yield client, rules


def answer_mentions(client, text):
    response = client.post("/api/ask", json={"question": f"What is the settlement code {text}?"})
    return response.status_code == 200 and text in response.text


def test_verifier_repro_adders_are_readers_of_app_folders(app):
    client, _ = app
    sign_in(client, "meera")
    response = client.post("/api/folders", json={"folder": "AddOnlyX", "readers": [], "everyone": False,
                                                 "adders": ["finance_user"]})
    assert response.status_code == 201
    # Everyone who can add can read, and the lists say so: no hidden reader.
    assert response.json()["readers"] == ["finance_user", "meera"]
    stored = store.top_folder_rules()[0]
    assert stored["readers"] == ["finance_user", "meera"] and stored["adders"] == ["finance_user", "meera"]
    access_lists = client.get("/api/upload/folder-access", params={"folder": "AddOnlyX"}).json()
    assert access_lists["readers"] == ["finance_user", "meera"]
    file_id = upload(client, folder="AddOnlyX", name="Settlement.pdf", data=PDF).json()["file_id"]

    # Edits get the same rule: an adder dropped from the readers stays a reader.
    response = client.patch("/api/folders/AddOnlyX", json={"readers": [], "everyone": False,
                                                           "adders": ["finance_user"]})
    assert response.status_code == 200 and response.json()["readers"] == ["finance_user", "meera"]

    sign_in(client, "finance_user")
    assert access.may_read("finance_user", "AddOnlyX/Settlement.pdf")
    assert move(client, file_id, "Finance/Reports").status_code == 200
    # Nobody outside the shown lists gains anything.
    for user in ("rohan", "ananya"):
        sign_in(client, user)
        assert not answer_mentions(client, SECRET)


def test_rows_stored_before_the_fix_treat_adders_as_readers(app):
    client, _ = app
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "Legacy", "readers": [], "adders": []}).status_code == 201
    # A v5 row written before the fix: finance_user may add but is not on the read list.
    with closing(sqlite3.connect(store.data_dir() / "catalog.sqlite3")) as db, db:
        db.execute("UPDATE folders SET readers = ?, adders = ? WHERE path = 'Legacy'",
                   (json.dumps(["meera"]), json.dumps(["finance_user", "meera"])))
    access.set_catalog_rules(store.top_folder_rules())
    assert access.may_add("finance_user", "Legacy") and access.may_read("finance_user", "Legacy/x.pdf")
    assert not access.may_read("rohan", "Legacy/x.pdf")
    _, grants, readers = access.rule_for("Legacy", "read")
    assert grants == ["user:finance_user", "user:meera"] and readers == ["finance_user", "meera"]


@pytest.fixture
def add_only(app):
    """A rules-file folder where Finance may add but only HR may read."""
    client, rules = app
    rules.write_text(rules.read_text(encoding="utf-8")
                     + "\nDrop:\n  read: [role:HR]\n  add: [role:HR, role:Finance]\n", encoding="utf-8")
    sign_in(client, "admin")
    assert client.post("/api/admin/rules/reload").status_code == 200
    sign_in(client, "meera")
    file_id = upload(client, folder="Drop", name="Settlement.pdf", data=PDF).json()["file_id"]
    sign_in(client, "finance_user")
    return client, file_id


def test_add_only_account_cannot_move_replace_or_delete_unreadable_files(add_only):
    client, file_id = add_only
    before = store.file_record(file_id)
    assert access.may_add("finance_user", "Drop") and not access.may_read("finance_user", "Drop/Settlement.pdf")
    assert move(client, file_id, "Finance/Reports").status_code == 404
    assert move(client, file_id, "Finance/Reports", confirm=True).status_code == 404
    assert replace(client, file_id, data=OTHER, name="Settlement.pdf").status_code == 404
    assert client.delete(f"/api/files/{file_id}").status_code == 404
    assert client.get("/api/upload/audience", params={"folder": "Finance", "file_id": file_id}).status_code == 404
    after = store.file_record(file_id)
    assert (after["folder"], after["name"], after["fingerprint"]) == (
        before["folder"], before["name"], before["fingerprint"])
    assert not answer_mentions(client, SECRET)
    assert all(hit["file_id"] != file_id for hit in ask(client, SECRET)["results"])
    # The store refuses as well, whoever calls it.
    for operation in (lambda: store.move("finance_user", file_id, "Finance"),
                      lambda: store.replace("finance_user", file_id, b"%PDF-x"),
                      lambda: store.delete("finance_user", file_id)):
        with pytest.raises(store.StoreError):
            operation()
    # HR, who may read and add, still can.
    sign_in(client, "meera")
    assert move(client, file_id, "HR").status_code == 200


def test_add_only_account_sees_no_names_counts_or_dates_of_unreadable_files(add_only):
    client, file_id = add_only
    assert upload(client, folder="Drop", name="Mine.pdf", data=OTHER).status_code == 201
    assert all(row["folder"] != "Drop" for row in client.get("/api/files").json())
    assert "Settlement" not in client.get("/api/files").text
    assert client.get("/api/files/search", params={"q": "Settlement"}).json() == []
    drop = next(row for row in client.get("/api/upload/folders").json() if row["folder"] == "Drop")
    assert (drop["file_count"], drop["total_files"], drop["last_added_at"]) == (0, 0, None)
    # Adding is still allowed (the folder rule says so), and HR sees both files.
    sign_in(client, "meera")
    names = {row["name"] for row in client.get("/api/files").json() if row["folder"] == "Drop"}
    assert names == {"Settlement.pdf", "Mine.pdf"}
    drop = next(row for row in client.get("/api/upload/folders").json() if row["folder"] == "Drop")
    assert (drop["file_count"], drop["total_files"]) == (2, 2)


def test_override_hiding_a_file_from_its_adders_hides_it_from_upload_lists(app):
    client, _ = app
    sign_in(client, "meera")
    file_id = upload(client, folder="HR", name="Settlement.pdf", data=PDF).json()["file_id"]
    sign_in(client, "admin")
    assert client.put(f"/api/admin/files/{file_id}/override", json={"grants": ["user:rohan"]}).status_code == 200
    sign_in(client, "meera")
    assert all(row["file_id"] != file_id for row in client.get("/api/files").json())
    assert move(client, file_id, "Policies", confirm=True).status_code == 404
    assert client.delete(f"/api/files/{file_id}").status_code == 404
    assert store.file_record(file_id)["folder"] == "HR"
