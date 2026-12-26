from datetime import datetime, timedelta
import unicodedata
from pathlib import Path

import anyio
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from rightview import store
from rightview.models import FakeModel, quote_first
from rightview.server import create_app
from rightview.upload_form import validate_folder, validate_name, validate_top_name
from test_access import SETTINGS
from test_documents import text_pdf
from test_my import loaded
from test_search_api import ask, sign_in


PAYSLIPS = "HR/Payslips/Rohan"
PDF = text_pdf(["Velvet comet marks the uploaded slip"])


@pytest.fixture
def upload_client(loaded, tmp_path, monkeypatch):
    rules = tmp_path / "rules.yaml"
    rules.write_bytes(SETTINGS.read_bytes())
    monkeypatch.setenv("RIGHTVIEW_MAX_UPLOAD_MB", "1")
    with TestClient(create_app(loaded, rules, FakeModel(quote_first))) as client:
        yield client, rules


def upload(client, folder=PAYSLIPS, name="slip.pdf", data=PDF, *, confirm=None):
    fields = {"folder": folder}
    if confirm is not None:
        fields["confirm_everyone"] = confirm
    return client.post("/api/files", data=fields, files={"file": (name, data)})


def replace(client, file_id, data=PDF, name="incoming.pdf"):
    return client.post(f"/api/files/{file_id}/replace", files={"file": (name, data)})


def move(client, file_id, folder, *, confirm=False):
    return client.post(f"/api/files/{file_id}/move",
                       json={"folder": folder, "confirm_everyone": confirm})


def audience(client, folder):
    return client.get("/api/upload/audience", params={"folder": folder})


def add(client, **kwargs):
    response = upload(client, **kwargs)
    assert response.status_code == 201
    return response.json()


def found(client, file_id, text):
    return any(hit["file_id"] == file_id and text in hit["text"]
               for hit in ask(client, text)["results"])


def writes():
    actions = {"add", "replace", "delete", "move"}
    return [(row["action"], row["file_id"]) for row in store.read_audit()[0]
            if row["action"] in actions]


def upload_routes(client):
    return [client.get("/api/upload/folders"), audience(client, PAYSLIPS),
            upload(client), client.get("/api/files"), replace(client, 1),
            client.delete("/api/files/1"), move(client, 1, "HR"),
            client.post("/api/folders", json={"folder": "HR/New"}),
            client.get("/api/files/search", params={"q": "payslip"})]


def test_s3_upload_and_audience(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    folders = {row["folder"]: row for row in client.get("/api/upload/folders").json()}
    assert set(folders) == {"HR", "HR/Compensation", "HR/Payslips", "HR/Payslips/Ananya",
                            PAYSLIPS, "HR/Reviews", "Policies"}
    assert {k: folders["Policies"][k] for k in ("everyone", "readers")} == {
        "everyone": True, "readers": ["ananya", "finance_user", "meera", "rohan"]}
    expected = {"can_add": True, "everyone": False, "readers": ["meera", "rohan"],
                "rule_folder": PAYSLIPS, "override": False, "usernames": ["meera", "rohan"]}
    assert audience(client, PAYSLIPS).json() == expected
    assert audience(client, PAYSLIPS + "/November").json() == expected
    assert audience(client, "Unmapped").json() == {"detail": "Adding files to this folder is not allowed"}

    result = add(client)
    file_id = result["file_id"]
    assert result == {"file_id": file_id, "folder": PAYSLIPS, "name": "slip.pdf",
                      "status": "ready", "reason": None}
    for username, visible in [("rohan", True), ("meera", True), ("ananya", False), ("finance_user", False)]:
        sign_in(client, username)
        assert found(client, file_id, "Velvet comet marks the uploaded slip") is visible
    sign_in(client, "rohan")
    assert client.get("/api/upload/folders").json() == []
    assert audience(client, "Policies").status_code == 403
    before = writes()
    assert upload(client, "Policies", confirm="true").status_code == 403
    assert writes() == before


def test_upload_routes_require_login_and_exclude_admin(upload_client):
    client, _ = upload_client
    assert [r.status_code for r in upload_routes(client)] == [401] * 9
    sign_in(client, "admin")
    assert [r.status_code for r in upload_routes(client)] == [403] * 9
    sign_in(client, "meera")
    del client.headers["X-CSRF-Token"]
    assert [r.status_code for r in upload_routes(client)] == [200, 200, 403, 200, 403, 403, 403, 403, 200]


def test_duplicate_does_not_overwrite_or_audit(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    before = writes()
    response = upload(client, data=text_pdf(["Crimson moon is the duplicate"]))
    assert response.status_code == 409 and response.json()["code"] == "exists"
    assert "Replace" in response.json()["detail"]
    assert writes() == before
    assert found(client, file_id, "Velvet comet marks the uploaded slip")
    assert not found(client, file_id, "Crimson moon is the duplicate")


def test_everyone_confirmation_and_move(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    before = writes()
    for response in (upload(client, "Policies"), upload(client, "Policies", confirm="false"),
                     move(client, file_id, "Policies")):
        assert response.status_code == 409 and response.json()["code"] == "confirm_everyone"
    assert writes() == before
    public = add(client, folder="Policies", name="public.pdf", confirm="true")
    assert public["folder"] == "Policies"
    result = move(client, file_id, "Policies", confirm=True)
    assert result.status_code == 200
    assert result.json()["folder"] == "Policies" and result.json()["has_override"] is False
    assert result.json()["audience"] == {"can_add": True, "everyone": True, "rule_folder": "Policies",
                                         "readers": ["ananya", "finance_user", "meera", "rohan"], "override": False,
                                         "usernames": ["ananya", "finance_user", "meera", "rohan"]}
    sign_in(client, "ananya")
    assert found(client, file_id, "Velvet comet marks the uploaded slip")
    sign_in(client, "meera")
    result = move(client, file_id, PAYSLIPS)
    assert result.status_code == 200 and result.json()["audience"]["readers"] == ["meera", "rohan"]
    sign_in(client, "ananya")
    assert not found(client, file_id, "Velvet comet marks the uploaded slip")


def test_move_preserves_override_and_reports_effective_readers(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    sign_in(client, "admin")
    response = client.put(f"/api/admin/files/{file_id}/override", json={"grants": ["role:HR"]})
    assert response.status_code == 200
    sign_in(client, "meera")
    before = client.get("/api/upload/audience", params={"folder": "Policies", "file_id": file_id})
    assert before.json() == {"can_add": True, "everyone": False, "readers": ["meera"], "rule_folder": None, "override": True,
                             "usernames": ["meera"]}
    assert next(row for row in client.get("/api/files").json() if row["file_id"] == file_id)["has_override"] is True
    response = move(client, file_id, "Policies")
    assert response.status_code == 200 and response.json()["has_override"] is True
    assert response.json()["audience"] == {"can_add": True, "everyone": False, "readers": ["meera"],
                                           "rule_folder": None, "override": True, "usernames": ["meera"]}
    assert found(client, file_id, "Velvet comet marks the uploaded slip")
    sign_in(client, "rohan")
    assert not found(client, file_id, "Velvet comet marks the uploaded slip")


@pytest.mark.parametrize("source, destination, expected", [
    ("HR", "HR/Payslips/Ananya", ["meera"]),
    ("HR/Payslips/Ananya", "HR", ["meera", "rohan"]),
])
def test_move_preview_matches_readers_of_saved_override_at_destination(upload_client, source, destination, expected):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client, folder="HR")["file_id"]
    sign_in(client, "admin")
    grants = ["role:HR", "user:rohan"]
    assert client.put(f"/api/admin/files/{file_id}/override", json={"grants": grants}).status_code == 200
    sign_in(client, "meera")
    if source != "HR":
        assert move(client, file_id, source).status_code == 200
    preview = client.get("/api/upload/audience", params={"folder": destination, "file_id": file_id})
    moved = move(client, file_id, destination)
    assert preview.status_code == moved.status_code == 200
    sign_in(client, "admin")
    files = client.get("/api/admin/access-map").json()["files"]
    actual = next(row for row in files if row["file_id"] == file_id)
    assert actual["folder"] == destination and actual["override"] == grants
    assert preview.json()["readers"] == preview.json()["usernames"] == actual["readers"] == expected
    assert moved.json()["audience"] == preview.json()


def test_folder_and_name_validation(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    before = writes()
    for folder in ("", "/HR", "HR/", "HR//x", "HR/../Policies", "HR/.", "HR\\x", "C:/HR",
                   "HR/control\x1f", "HR/control\x7f", "HR/CON", "HR/NUL.txt", "HR/COM1",
                   "HR/trailing.", "HR/trailing ", "HR/" + "x" * 256):
        for response in (upload(client, folder), audience(client, folder), move(client, file_id, folder)):
            assert response.status_code == 422 and response.json() == {"detail": "Invalid request"}
    for name in ("../slip.pdf", "..", "/slip.pdf", "a/b.pdf", "a\\b.pdf", "C:\\slip.pdf", "C:slip.pdf",
                 "a\n.pdf", "a\x7f.pdf", "NUL.pdf", "COM1.pdf", "LPT9.pdf", "slip.pdf.", "slip.pdf ",
                 "x" * 252 + ".pdf"):
        for response in (upload(client, name=name), replace(client, file_id, name=name)):
            assert response.status_code == 422 and response.json() == {"detail": "Invalid request"}
    response = client.post("/api/files", data={"folder": PAYSLIPS},
                           files=[("file", ("one.pdf", PDF)), ("file", ("two.pdf", PDF))])
    assert response.status_code == 422
    assert writes() == before


def test_pdf_checks_and_unreadable_reason(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    before = writes()
    too_big = PDF.ljust(1024 * 1024 + 1, b" ")
    for name, data, expected in [("text.txt", PDF, 415), ("bad.pdf", b"private bytes", 415),
                                 ("huge.pdf", too_big, 413)]:
        for response in (upload(client, name=name, data=data), replace(client, file_id, data, name)):
            assert response.status_code == expected and "private bytes" not in response.text
    assert writes() == before
    assert replace(client, file_id, PDF.ljust(1024 * 1024, b" ")).status_code == 200
    marker = "Private scarlet telescope"
    unreadable = add(client, name="unreadable.pdf", data=text_pdf([marker], encrypted=True))
    assert unreadable == {"file_id": unreadable["file_id"], "folder": PAYSLIPS, "name": "unreadable.pdf",
                          "status": "unreadable", "reason": "password-protected"}
    listed = client.get("/api/files")
    assert any(unreadable.items() <= row.items() and not row["has_override"] for row in listed.json())
    assert marker not in listed.text
    assert not found(client, unreadable["file_id"], marker)


def test_oversized_stream_stops_before_next_chunk(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    request = client.build_request("POST", "/api/files")
    headers = [(key.lower(), value) for key, value in request.headers.raw if key.lower() != b"content-length"]
    headers.append((b"content-type", b"multipart/form-data; boundary=uploadtest"))
    scope = {"type": "http", "method": "POST", "scheme": "http", "path": "/api/files",
             "root_path": "", "query_string": b"", "headers": headers}
    first_chunk = (b'--uploadtest\r\nContent-Disposition: form-data; name="folder"\r\n\r\n'
                   b'HR\r\n--uploadtest\r\nContent-Disposition: form-data; name="file"; filename="x.pdf"\r\n\r\n'
                   + PDF.ljust(1024 * 1024 + 16, b" "))
    chunks = iter((first_chunk,))
    messages = []

    async def receive():
        return {"type": "http.request", "body": next(chunks), "more_body": True}

    async def send(message):
        messages.append(message)

    anyio.run(client.app, scope, receive, send)
    assert messages[0]["status"] == 413


def test_replace_delete_list_and_missing_file_privacy(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    entry = add(client)
    file_id = entry["file_id"]
    sign_in(client, "finance_user")
    finance_files = client.get("/api/files").json()
    assert finance_files and all(row["folder"].startswith("Finance/") for row in finance_files)
    before = writes()
    for item in (file_id, 2**63):
        for response in (replace(client, item), client.delete(f"/api/files/{item}"), move(client, item, "Finance")):
            assert response.status_code == 404 and response.json() == {"detail": "File not found"}
    sign_in(client, "meera")
    assert move(client, file_id, "Finance").status_code == 403
    assert writes() == before
    assert any(entry.items() <= row.items() and not row["has_override"] for row in client.get("/api/files").json())
    replacement = "Sapphire bridge marks the replacement"
    result = replace(client, file_id, text_pdf([replacement]), name=entry["name"])
    assert result.status_code == 200 and result.json() == entry
    audit, _ = store.read_audit(action="replace")
    assert audit[0]["name"] == entry["name"] and audit[0]["details"] is None
    assert found(client, file_id, replacement)
    assert not found(client, file_id, "Velvet comet marks the uploaded slip")
    assert client.delete(f"/api/files/{file_id}").status_code == 200
    assert not found(client, file_id, replacement)
    assert all(row["file_id"] != file_id for row in client.get("/api/files").json())
    assert writes()[:2] == [("delete", file_id), ("replace", file_id)]


def test_replace_renames_file_and_citation_and_keeps_override(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    entry = add(client)
    file_id = entry["file_id"]
    sign_in(client, "admin")
    assert client.put(f"/api/admin/files/{file_id}/override", json={"grants": ["role:HR"]}).status_code == 200

    sign_in(client, "meera")
    name = "corrected.pdf"
    text = "Sapphire bridge marks the corrected slip"
    result = replace(client, file_id, text_pdf([text]), name=name)
    assert result.status_code == 200 and result.json() == {**entry, "name": name}
    expected = {**entry, "name": name, "has_override": True}
    assert any(expected.items() <= row.items() for row in client.get("/api/files").json())
    citation = client.post("/api/ask", json={"question": text}).json()["sources"][0]
    assert (citation["file_id"], citation["folder"], citation["name"]) == (file_id, PAYSLIPS, name)
    audit, _ = store.read_audit(action="replace")
    assert audit[0]["name"] == name and audit[0]["details"] == {"previous_name": entry["name"]}
    sign_in(client, "rohan")
    assert not found(client, file_id, text)


def test_replace_name_conflict_leaves_catalog_store_and_search_unchanged(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    taken_name = "taken.pdf"
    other_id = add(client, name=taken_name, data=text_pdf(["Antique clock marks the other slip"]))["file_id"]
    before = {i: (dict(store.file_record(i)), store.read_bytes(i)) for i in (file_id, other_id)}
    def stored_names():
        return {path.name for path in (store.data_dir() / "files").iterdir()}

    names = stored_names()
    before_writes = writes()
    question = "Velvet comet marks the uploaded slip"
    hits = ask(client, question)
    response = replace(client, file_id, text_pdf(["Conflicting replacement content"]), name=taken_name)
    assert response.status_code == 409
    assert response.json() == {"code": "exists", "detail": "A file with that name already exists in this folder."}
    assert {i: (dict(store.file_record(i)), store.read_bytes(i)) for i in before} == before
    assert stored_names() == names and writes() == before_writes
    assert ask(client, question) == hits


def test_all_upload_routes_refuse_invalid_rules(upload_client):
    client, rules = upload_client
    sign_in(client, "admin")
    rules.write_text("invalid: [", encoding="utf-8")
    assert client.post("/api/admin/rules/reload").json()["ok"] is False
    sign_in(client, "meera")
    before = writes()
    for response in upload_routes(client):
        assert response.status_code == 409
        assert response.json() == {"detail": "Folder rules are invalid. Reload a valid file first."}
    assert writes() == before


def test_audience_file_id_requires_edit_access(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    response = client.get("/api/upload/audience", params={"folder": "Policies", "file_id": file_id})
    assert response.json()["override"] is False
    assert response.json()["everyone"] is True
    sign_in(client, "finance_user")
    assert client.get("/api/upload/audience", params={"folder": "Finance", "file_id": file_id}).status_code == 404


def test_everyone_override_requires_move_confirmation(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    sign_in(client, "admin")
    assert client.put(f"/api/admin/files/{file_id}/override", json={"grants": ["everyone"]}).status_code == 200
    sign_in(client, "meera")
    response = client.get("/api/upload/audience", params={"folder": "HR", "file_id": file_id})
    assert response.json()["everyone"] is True and response.json()["override"] is True
    assert move(client, file_id, "HR").status_code == 409
    assert move(client, file_id, "HR", confirm=True).status_code == 200


def test_file_details_follow_add_and_replace_but_not_move(upload_client):
    client, rules = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]

    def details(row):
        return row["size_bytes"], row["added_at"], row["added_by"]

    def listed():
        return next(row for row in client.get("/api/files").json() if row["file_id"] == file_id)

    added = listed()
    added_at = added["added_at"]
    assert details(added) == (len(PDF), store.read_audit(action="add")[0][0]["occurred_at"], "meera")
    assert datetime.fromisoformat(added_at).utcoffset() == timedelta(0)
    assert details(move(client, file_id, "HR").json()) == details(added)
    assert details(listed()) == details(added)
    # Let a different existing user replace the file under a reloaded rule.
    rules.write_text("HR: {read: [role:HR, role:Finance], add: [role:HR, role:Finance]}\n")
    sign_in(client, "admin")
    assert client.post("/api/admin/rules/reload").json()["ok"]
    sign_in(client, "finance_user")
    new_pdf = text_pdf(["Replacement PDF with different content and byte length"])
    assert replace(client, file_id, new_pdf).status_code == 200
    updated = listed()
    assert details(updated) == (len(new_pdf), store.read_audit(action="replace")[0][0]["occurred_at"], "finance_user")
    assert updated["added_at"] > added_at


def test_create_folder(upload_client):
    client, _ = upload_client
    folder = "HR/Payslips/Kiran"

    def create(path):
        return client.post("/api/folders", json={"folder": path})

    for user in ("finance_user", "rohan"):
        sign_in(client, user)
        response = create(folder)
        assert response.status_code == 403
        assert response.json() == {"detail": "Adding folders here is not allowed"}
    sign_in(client, "meera")
    assert create("HR/../Policies").status_code == 422
    assert client.post("/api/folders", json={"folder": folder, "extra": True}).status_code == 422
    response = create(folder)
    assert response.status_code == 201
    audit = store.read_audit(action="folder")[0]
    assert [(row["username"], row["folder"], row["file_id"]) for row in audit] == [("meera", folder, None)]
    expected = {"folder": folder, "everyone": False, "readers": ["meera"], "personal_owner": "Kiran",
                "file_count": 0, "total_files": 0, "readers_vary": False,
                "last_added_at": audit[0]["occurred_at"], "created": True,
                "can_edit_access": False, "can_delete": True}
    assert response.json() == expected
    assert expected in client.get("/api/upload/folders").json()
    for path in ("HR", "HR/Reviews", folder):
        response = create(path)
        assert response.status_code == 409
        assert response.json() == {"code": "exists", "detail": "That folder already exists."}
    assert store.read_audit(action="folder")[0] == audit
    incoming = add(client, folder=folder)
    assert incoming["folder"] == folder
    other = add(client, folder="HR", name="move.pdf")
    assert move(client, other["file_id"], folder).status_code == 200


def test_folder_list_includes_file_ancestors_and_current_details(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    folders = client.get("/api/upload/folders").json()
    counts = {"HR": 1, "HR/Compensation": 1, "HR/Payslips": 0, "HR/Payslips/Ananya": 2,
              PAYSLIPS: 2, "HR/Reviews": 1, "Policies": 5}
    assert [row["folder"] for row in folders] == sorted(counts)
    totals = {"HR": 7, "HR/Compensation": 1, "HR/Payslips": 4, "HR/Payslips/Ananya": 2,
              PAYSLIPS: 2, "HR/Reviews": 1, "Policies": 5}
    files = client.get("/api/files").json()
    for row in folders:
        folder = row["folder"]
        assert row["file_count"] == counts[folder] and row["created"] is False
        assert row["total_files"] == totals[folder]
        assert row["last_added_at"] == max(
            (file["added_at"] for file in files
             if file["folder"] == folder or file["folder"].startswith(folder + "/")), default=None)
    by_path = {row["folder"]: row for row in folders}
    assert by_path[PAYSLIPS]["personal_owner"] == "Rohan"
    assert by_path["Policies"]["personal_owner"] is None
    sign_in(client, "finance_user")
    assert [row["folder"] for row in client.get("/api/upload/folders").json()] == [
        "Finance", "Finance/Contracts", "Finance/Invoices", "Finance/Orders", "Finance/Reports"]
    for user in ("rohan", "ananya"):
        sign_in(client, user)
        assert client.get("/api/upload/folders").json() == []


def test_folder_totals_count_only_readable_files_in_the_subtree(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    slip = add(client)
    sign_in(client, "admin")
    assert client.put(f"/api/admin/files/{slip['file_id']}/override",
                      json={"grants": ["user:rohan"]}).status_code == 200
    sign_in(client, "meera")
    by_path = {row["folder"]: row for row in client.get("/api/upload/folders").json()}
    for folder, total in (("HR", 7), ("HR/Payslips", 4), (PAYSLIPS, 2)):
        assert by_path[folder]["total_files"] == total
    # Direct counts also include only readable files (D80).
    assert by_path[PAYSLIPS]["file_count"] == 2
    assert by_path["HR/Payslips"]["file_count"] == 0
    assert by_path["HR/Payslips"]["last_added_at"] is not None
    assert by_path["HR/Payslips"]["personal_owner"] is None
    hidden = next(row["added_at"] for row in store.access_files() if row["file_id"] == slip["file_id"])
    assert by_path["HR/Payslips"]["last_added_at"] < hidden
    assert by_path[PAYSLIPS]["last_added_at"] < hidden


def test_folder_reader_variation_in_demo(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    folders = {row["folder"]: row["readers_vary"] for row in client.get("/api/upload/folders").json()}
    assert {path for path, varies in folders.items() if varies} == {"HR", "HR/Payslips"}
    assert folders["HR/Reviews"] is False
    assert folders[PAYSLIPS] is False


def test_access_page_lists_empty_folders_created_in_the_app(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "HR/New/Empty"}).status_code == 201
    sign_in(client, "admin")
    folders = {row["folder"]: row for row in client.get("/api/admin/access-map").json()["folders"]}
    for folder in ("HR/New", "HR/New/Empty"):
        assert folders[folder]["readers"] == folders[folder]["adders"] == ["meera"]
        assert folders[folder]["read_from"] == folders[folder]["add_from"] == "HR"


@pytest.mark.parametrize("case, varies", [
    ("private subfolder", True), ("hidden subfolder", False), ("inherited subfolder", False),
    ("adds readers", True), ("removes readers", True), ("hidden file", False),
])
def test_folder_reader_variation_respects_visibility(upload_client, case, varies):
    client, rules = upload_client
    base = "HR/Scope"
    audience = "role:HR" if case == "adds readers" else "everyone"
    extra = {
        "private subfolder": f"{base}/Inner/Child:\n  read: [role:HR]\n",
        "hidden subfolder": f"{base}/Inner/Child:\n  read: [user:rohan]\n  add: []\n",
        "inherited subfolder": f"{base}/Inner: {{}}\nArchive/Unmapped: {{}}\n",
    }
    rules.write_text(rules.read_text(encoding="utf-8") + f"\n{base}:\n  read: [{audience}]\n" + extra.get(case, ""),
                     encoding="utf-8")
    sign_in(client, "admin")
    assert client.post("/api/admin/rules/reload").json()["ok"]
    if case in {"adds readers", "removes readers", "hidden file"}:
        sign_in(client, "meera")
        file = add(client, folder=base, confirm="true")
        sign_in(client, "admin")
        grants = {"adds readers": ["user:meera", "user:rohan"], "removes readers": ["user:meera"],
                  "hidden file": ["user:rohan"]}[case]
        assert client.put(f"/api/admin/files/{file['file_id']}/override", json={"grants": grants}).status_code == 200
    sign_in(client, "meera")
    folders = {row["folder"]: row for row in client.get("/api/upload/folders").json()}
    assert "Archive/Unmapped" not in folders
    if case == "inherited subfolder":
        assert f"{base}/Inner" in folders
    assert folders[base]["readers_vary"] is varies
    if case in {"private subfolder", "hidden subfolder"}:
        response = client.post("/api/folders", json={"folder": f"{base}/Inner"})
        assert response.status_code == 201
        assert response.json()["readers_vary"] is varies


def test_audience_usernames_list_the_accounts_that_can_read(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    assert audience(client, "HR/Reviews/New").json()["usernames"] == ["meera"]
    assert audience(client, "HR/Payslips/Kiran").json()["usernames"] == ["meera"]
    assert audience(client, PAYSLIPS + "/Extra").json()["usernames"] == ["meera", "rohan"]
    everyone = audience(client, "Policies/Travel").json()
    assert everyone["everyone"] is True
    assert everyone["usernames"] == ["ananya", "finance_user", "meera", "rohan"]


def test_file_search_checks_read_access_and_does_not_audit(upload_client):
    client, _ = upload_client

    def search(q):
        return client.get("/api/files/search", params={"q": q})

    sign_in(client, "meera")
    before = store.read_audit()
    slips = search("  PAYSLIP  ").json()
    assert len(slips) == 4 and all(row["folder"].startswith("HR/Payslips/") and not row["view_only"] for row in slips)
    assert len(search("meera").json()) == 12
    assert store.read_audit() == before
    sign_in(client, "finance_user")
    matched = search("2026").json()
    assert {row["folder"] for row in matched} == {"Finance/Invoices", "Finance/Orders", "Finance/Reports", "Policies"}
    assert all(row["view_only"] == (row["folder"] == "Policies") for row in matched)
    policy = next(row for row in matched if row["view_only"])
    sign_in(client, "admin")
    assert client.put(f"/api/admin/files/{policy['file_id']}/override", json={"grants": ["role:HR"]}).status_code == 200
    assert search("2026").status_code == 403
    sign_in(client, "rohan")
    assert search("2026").json() == {"detail": "Search is for people who can add files"}
    assert search("2026").status_code == 403
    sign_in(client, "finance_user")
    assert search("2026").json() == [row for row in matched if row != policy]
    for q in (" a ", "a" * 101):
        assert search(q).status_code == 422


def test_file_search_orders_metadata_and_limits_results(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    for folder in ("HR", "HR/Reviews"):
        for i in range(26):
            store.add("meera", folder, f"batch-{i:02d}.pdf", PDF)
    with store._catalog() as (db, _):
        db.execute("""UPDATE files SET added_at = CASE
                       WHEN name = 'batch-00.pdf' THEN NULL
                       WHEN name = 'batch-25.pdf' THEN '2026-12-20T12:00:00+00:00'
                       ELSE '2026-12-20T11:00:00+00:00' END WHERE name LIKE 'batch-%'""")
    rows = client.get("/api/files/search", params={"q": "batch-"}).json()
    expected = ["HR/Reviews/batch-25.pdf", "HR/batch-25.pdf"] + sorted(
        f"{folder}/batch-{i:02d}.pdf" for folder in ("HR", "HR/Reviews") for i in range(1, 25))
    assert [f"{row['folder']}/{row['name']}" for row in rows] == expected


INVISIBLE = ["\u200b", "\u200e", "\u202e", "\ufeff", "\u00a0", "\u3000", "\u2028", "\u2029", "\u2060", "\u3164"]
# Default_Ignorable_Code_Point and other blank characters from the Dec 22 verifier run (C2):
# variation selectors, Mongolian free variation selectors, Hangul and Khitan fillers, tags.
INVISIBLE += ["\ufe0f", "\ufe00", "\ufe0e", "\U000E0100", "\u180b", "\u180c", "\u180f", "\U00016FE4",
              "\u00ad", "\u034f", "\u061c", "\u115f", "\u1160", "\u17b4", "\uffa0", "\U0001BCA0",
              "\U0001D173", "\U000E0001", "\U000E0020", "\u2800", "\ufff0", "\U0001D159"]
INVISIBLE_DETAIL = {"detail": "Folder and file names cannot contain invisible characters or special spaces."}


@pytest.mark.parametrize("char", INVISIBLE)
def test_invisible_and_special_space_characters_are_refused(upload_client, char):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    before = writes()
    folders_before = store.created_folders()
    for folder in (f"HR{char}", f"{char}HR", f"H{char}R", f"HR/Sub{char}", f"Team{char}Plans"):
        response = client.post("/api/folders", json={"folder": folder, **({} if "/" in folder else {"readers": []})})
        assert response.status_code == 422 and response.json() == INVISIBLE_DETAIL, (folder, response.text)
        for response in (upload(client, folder), move(client, file_id, folder)):
            assert response.status_code == 422 and response.json() == INVISIBLE_DETAIL
    for name in (f"slip{char}.pdf", f"{char}slip.pdf"):
        for response in (upload(client, name=name), replace(client, file_id, name=name)):
            assert response.status_code == 422 and response.json() == INVISIBLE_DETAIL
    assert store.created_folders() == folders_before
    assert writes() == before


NFC_DETAIL = {"detail": "Folder and file names must use composed characters (Unicode NFC) and cannot start "
                       "with a combining mark."}
LOOKALIKE_DETAIL = {"detail": "Folder and file names cannot mix Latin letters with Cyrillic or Greek letters."}


@pytest.mark.parametrize("folder, detail", [
    ("HR\ufe0f", INVISIBLE_DETAIL), ("HR\ufe00", INVISIBLE_DETAIL), ("HR\U000E0100", INVISIBLE_DETAIL),
    ("HR\u180b", INVISIBLE_DETAIL), ("HR\u180f", INVISIBLE_DETAIL), ("HR\U00016FE4", INVISIBLE_DETAIL),
    ("Policies\ufe0e", INVISIBLE_DETAIL), ("Finance\u180c", INVISIBLE_DETAIL), ("\ufe0f", INVISIBLE_DETAIL),
    ("\u0300", NFC_DETAIL), ("\u0301HR", NFC_DETAIL), ("HR\u0301", NFC_DETAIL), ("Cafe\u0301", NFC_DETAIL),
    ("\u041dR", LOOKALIKE_DETAIL), ("H\u0420", LOOKALIKE_DETAIL), ("P\u03bflicies", LOOKALIKE_DETAIL),
])
def test_look_alike_folder_and_file_names_are_refused(upload_client, folder, detail):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client)["file_id"]
    folders_before, before = store.created_folders(), writes()
    for path in (folder, f"HR/{folder}"):
        response = client.post("/api/folders", json={"folder": path, **({} if "/" in path else {"readers": []})})
        assert response.status_code == 422 and response.json() == detail, (path, response.text)
        assert move(client, file_id, path).json() == detail
    # A combining mark is refused at the start of a name; later on it may combine with a letter.
    names = [f"{folder}.pdf"] + ([] if unicodedata.category(folder[0]) == "Mn" else [f"slip {folder}.pdf"])
    for name in names:
        for response in (upload(client, name=name), replace(client, file_id, name=name)):
            assert response.status_code == 422 and response.json() == detail, (name, response.text)
    assert store.created_folders() == folders_before and writes() == before
    assert store.top_folder_rules() == []


def test_whole_script_names_and_demo_names_stay_allowed(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    for folder in ("ಮಾನವ ಸಂಪನ್ಮೂಲ", "मानव संसाधन", "Café"):
        response = client.post("/api/folders", json={"folder": folder, "readers": []})
        assert response.status_code == 201, (folder, response.text)
        assert upload(client, folder, name=f"{folder} 2027.pdf").status_code == 201
    # Subfolders keep the wider rules: any one script, and Latin mixed with an Indic script.
    for folder in ("HR/Отдел кадров", "HR/Ομάδα", "HR/HR ಮಾನವ 2027"):
        response = client.post("/api/folders", json={"folder": folder})
        assert response.status_code == 201, (folder, response.text)
        assert upload(client, folder, name=f"{folder.split('/')[-1]} 2027.pdf").status_code == 201
    # Mixing within a name is refused, also for file names.
    assert upload(client, "HR/Ομάδα", name="Ομάδα plan.pdf").json() == LOOKALIKE_DETAIL
    for path in (Path(__file__).parents[1] / "demo").rglob("*.pdf"):
        relative = path.relative_to(Path(__file__).parents[1] / "demo")
        validate_folder(relative.parent.as_posix())
        validate_name(relative.name)


def test_plain_spaces_and_letters_from_other_scripts_stay_allowed(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "HR/Team Plans"}).status_code == 201
    assert client.post("/api/folders", json={"folder": "HR/ಕನ್ನಡ ಫೈಲ್"}).status_code == 201
    assert upload(client, "HR/Team Plans", name="Café plan 2027.pdf").status_code == 201


TOP_NAME_DETAIL = {"detail": "Main folder names can use one alphabet (English letters, or one Indian script), "
                             "digits, spaces and _ - . & ( ) ,"}


@pytest.mark.parametrize("folder", [
    "\u13bb\u13a1",          # Cherokee "HR"
    "\ua4e7\ua4e3",          # Lisu "HR"
    "H\u13a1", "H\ua4e3",    # Latin mixed with Cherokee or Lisu
    "\u041e\u0442\u0434\u0435\u043b",  # Cyrillic only
    "\u0395\u03bb\u03bb\u03ac\u03b4\u03b1",  # Greek only
    "\u029c\u0280",          # IPA small capitals
    "H\u0336R", "H\u0332R",  # Latin with a combining mark
    "Legal \u0c95\u0ca8\u0ccd\u0ca8\u0ca1",  # Latin mixed with Kannada
    "\u0915\u0ca8",          # Devanagari mixed with Kannada
    "HR!", "HR\u00d7", "HR\u0964",  # signs outside the list (Devanagari danda too)
])
def test_top_level_folder_names_use_one_allowed_alphabet(upload_client, folder):
    client, _ = upload_client
    sign_in(client, "meera")
    before = store.created_folders()
    response = client.post("/api/folders", json={"folder": folder, "readers": []})
    assert response.status_code == 422 and response.json() == TOP_NAME_DETAIL, (folder, response.text)
    assert store.created_folders() == before and store.top_folder_rules() == []


def test_top_level_allow_list_accepts_english_and_indian_scripts(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    for folder in ("Legal", "R\u00e9sum\u00e9s", "R&D (2027)", "Q1_plans-v2.0, draft",
                   "\u0cae\u0cbe\u0ca8\u0cb5 \u0cb8\u0c82\u0caa\u0ca8\u0ccd\u0cae\u0cc2\u0cb2",
                   "\u092e\u093e\u0928\u0935 \u0938\u0902\u0938\u093e\u0927\u0928",
                   "\u0bae\u0ba9\u0bbf\u0ba4\u0bb5\u0bb3\u0bae\u0bcd"):
        response = client.post("/api/folders", json={"folder": folder, "readers": []})
        assert response.status_code == 201, (folder, response.text)
    # Characters that NFKC turns into allowed ones still meet the clash check.
    for folder in ("\uff28\uff32", "\U0001d407\U0001d411"):
        assert client.post("/api/folders", json={"folder": folder, "readers": []}).status_code == 409
    # A subfolder may still be named in one other script, such as Cyrillic.
    assert client.post("/api/folders", json={"folder": "HR/\u041e\u0442\u0434\u0435\u043b"}).status_code == 201


def test_folder_list_hides_folders_known_only_from_unreadable_files(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    file_id = add(client, folder="HR/Project Falcon")["file_id"]
    listed = lambda: [row["folder"] for row in client.get("/api/upload/folders").json()]
    assert "HR/Project Falcon" in listed()
    store.set_override("admin", file_id, ["role:Finance"])
    assert "HR/Project Falcon" not in listed() and "HR" in listed()
    # The name is still taken: the 409 is the accepted disclosure (D20).
    assert client.post("/api/folders", json={"folder": "HR/Project Falcon"}).status_code == 409
    # A folder made in the app is listed whatever happens to the files in it.
    assert client.post("/api/folders", json={"folder": "HR/Plans"}).status_code == 201
    store.set_override("admin", add(client, folder="HR/Plans")["file_id"], [])
    assert "HR/Plans" in listed()


@pytest.mark.parametrize("folder", ["Pol\u0131cies", "POL\u0130CIES", "Wor\u0138"])
def test_latin_letters_that_pass_for_english_ones_are_refused(folder):
    with pytest.raises(HTTPException):
        validate_top_name(folder)
