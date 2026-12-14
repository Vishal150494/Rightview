import anyio
import pytest
from fastapi.testclient import TestClient

from rightview import store
from rightview.models import FakeModel, quote_first
from rightview.server import create_app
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
            client.delete("/api/files/1"), move(client, 1, "HR")]


def test_s3_upload_and_audience(upload_client):
    client, _ = upload_client
    sign_in(client, "meera")
    folders = {row["folder"]: row for row in client.get("/api/upload/folders").json()}
    assert set(folders) == {"HR", "HR/Payslips/Ananya", PAYSLIPS, "Policies"}
    assert folders["Policies"] == {"folder": "Policies", "everyone": True,
                                    "readers": ["ananya", "finance_user", "meera", "rohan"]}
    expected = {"can_add": True, "everyone": False, "readers": ["meera", "rohan"],
                "rule_folder": PAYSLIPS, "override": False}
    assert audience(client, PAYSLIPS).json() == expected
    assert audience(client, PAYSLIPS + "/November").json() == expected
    assert audience(client, "Unmapped").json() == {
        "can_add": False, "everyone": False, "readers": [], "rule_folder": None, "override": False}

    result = add(client)
    file_id = result["file_id"]
    assert result == {"file_id": file_id, "folder": PAYSLIPS, "name": "slip.pdf",
                      "status": "ready", "reason": None}
    for username, visible in [("rohan", True), ("meera", True), ("ananya", False), ("finance_user", False)]:
        sign_in(client, username)
        assert found(client, file_id, "Velvet comet marks the uploaded slip") is visible
    sign_in(client, "rohan")
    assert client.get("/api/upload/folders").json() == []
    assert audience(client, "Policies").json()["can_add"] is False
    before = writes()
    assert upload(client, "Policies", confirm="true").status_code == 403
    assert writes() == before


def test_upload_routes_require_login_and_exclude_admin(upload_client):
    client, _ = upload_client
    assert [r.status_code for r in upload_routes(client)] == [401] * 7
    sign_in(client, "admin")
    assert [r.status_code for r in upload_routes(client)] == [403] * 7
    sign_in(client, "meera")
    del client.headers["X-CSRF-Token"]
    assert [r.status_code for r in upload_routes(client)] == [200, 200, 403, 200, 403, 403, 403]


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
                                         "readers": ["ananya", "finance_user", "meera", "rohan"], "override": False}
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
    assert before.json() == {"can_add": True, "everyone": False, "readers": ["meera"], "rule_folder": None, "override": True}
    assert next(row for row in client.get("/api/files").json() if row["file_id"] == file_id)["has_override"] is True
    response = move(client, file_id, "Policies")
    assert response.status_code == 200 and response.json()["has_override"] is True
    assert response.json()["audience"] == {"can_add": True, "everyone": False, "readers": ["meera"],
                                           "rule_folder": None, "override": True}
    assert found(client, file_id, "Velvet comet marks the uploaded slip")
    sign_in(client, "rohan")
    assert not found(client, file_id, "Velvet comet marks the uploaded slip")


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
    assert {**unreadable, "has_override": False} in listed.json() and marker not in listed.text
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
    assert {**entry, "has_override": False} in client.get("/api/files").json()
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
    assert {**entry, "name": name, "has_override": True} in client.get("/api/files").json()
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
