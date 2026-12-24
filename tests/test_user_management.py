"""Admin user management and changing your own password (D83)."""
import logging
import os
import secrets

import pytest
from fastapi.testclient import TestClient

from rightview import access, accounts, store
from rightview import search as search_module
from rightview.server import create_app
from test_access import SETTINGS
from test_auth_api import login
from test_my import loaded
from test_search_api import sign_in


NEW = "kiran.n-1"


def password():
    return "Pw-" + secrets.token_urlsafe(12)


@pytest.fixture
def client(loaded, tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_bytes(SETTINGS.read_bytes())
    with TestClient(create_app(loaded, rules)) as client:
        yield client


def add(client, username=NEW, secret=None, **fields):
    body = {"username": username, "full_name": "Kiran Nair", "roles": ["Employee"],
            "employee_folder": None, "password": secret or password(), **fields}
    return client.post("/api/admin/users", json=body)


def sign_in_as(client, username, secret):
    response = client.post("/api/login", json={"username": username, "password": secret})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client.cookies.get("rv_session")


def account_audit():
    return [(row["username"], row["action"], row["details"]) for row in store.read_audit()[0]
            if row["action"] in ("user_add", "user_remove", "password_reset", "password_change")][::-1]


def test_add_reset_and_remove_user(client, caplog):
    caplog.set_level(logging.DEBUG)
    secret = password()
    sign_in(client, "admin")
    response = add(client, secret=secret, roles=["Employee", "Sales"], employee_folder="HR/Payslips/Kiran")
    assert response.status_code == 201
    assert response.json() == {"username": NEW, "roles": ["Employee", "Sales"], "employee_folder": "Kiran",
                               "full_name": "Kiran Nair"}
    page = client.get("/api/admin/users").json()
    assert NEW in [row["username"] for row in page["users"]]
    assert {"Admin", "Employee", "Finance", "HR", "Sales"} <= set(page["roles"])
    assert access.may_read(NEW, "Policies/new.pdf")
    assert add(client).status_code == 409
    assert add(client, "meera").json() == {"detail": "That username is already taken."}

    other = TestClient(client.app)
    sign_in_as(other, NEW, secret)
    assert other.get("/api/me").json()["username"] == NEW
    reset = password()
    assert client.post(f"/api/admin/users/{NEW}/password", json={"password": reset}).status_code == 200
    assert other.get("/api/me").status_code == 401
    assert not accounts.check_password(NEW, secret) and accounts.check_password(NEW, reset)
    sign_in_as(other, NEW, reset)
    assert other.get("/api/me").status_code == 200

    assert client.delete(f"/api/admin/users/{NEW}").status_code == 200
    assert other.get("/api/me").status_code == 401
    assert accounts.get_user(NEW) is None
    assert not access.may_read(NEW, "Policies/new.pdf")
    assert other.post("/api/login", json={"username": NEW, "password": reset}).status_code == 401
    assert client.delete(f"/api/admin/users/{NEW}").status_code == 404
    assert client.post(f"/api/admin/users/{NEW}/password", json={"password": reset}).status_code == 404

    assert account_audit() == [("admin", "user_add", {"username": NEW}),
                               ("admin", "password_reset", {"username": NEW}),
                               ("admin", "user_remove", {"username": NEW})]
    rows = str(store.read_audit()[0])
    for value in (secret, reset):
        assert value not in rows and value not in caplog.text
        assert value not in str(page) and value not in response.text


@pytest.mark.parametrize("fields", [
    {"username": "a"}, {"username": "Upper"}, {"username": "a b"}, {"username": "x" * 33},
    {"username": ".."}, {"username": "..."}, {"username": "a..b"}, {"username": "ab.."}, {"username": ".kiran"},
    {"username": "_kiran"}, {"username": "-kiran"},
    {"roles": []}, {"roles": ["HR", "Admin"]}, {"roles": ["9x"]}, {"roles": ["HR", "HR"]},
    {"employee_folder": "HR/Payslips/A/B"}, {"employee_folder": ".."}, {"password": "short-pass1"},
    {"password": "€" * 25}, {"extra": True},
])
def test_add_user_validation(client, fields):
    sign_in(client, "admin")
    response = add(client, **fields)
    assert response.status_code == 422
    assert accounts.get_user(fields.get("username", NEW)) is None
    assert account_audit() == []


def test_short_password_messages(client):
    sign_in(client, "admin")
    assert add(client, secret="x" * 11).json() == {"detail": "Use at least 12 characters."}
    assert client.post("/api/admin/users/rohan/password",
                       json={"password": "x" * 11}).json() == {"detail": "Use at least 12 characters."}


def test_admin_cannot_remove_self_or_last_admin(client):
    sign_in(client, "admin")
    response = client.delete("/api/admin/users/admin")
    assert response.status_code == 409 and response.json() == {"detail": "You cannot remove your own account."}
    secret = password()
    assert add(client, "boss", secret=secret, roles=["Admin"]).status_code == 201
    boss = TestClient(client.app)
    sign_in_as(boss, "boss", secret)
    assert boss.delete("/api/admin/users/admin").status_code == 200
    response = boss.delete("/api/admin/users/boss")
    assert response.status_code == 409
    accounts.create_user("spare", secret, ["Admin"], None)
    assert accounts.remove_user("boss", "spare") is None
    with pytest.raises(accounts.LastAdmin, match="last admin"):
        accounts.remove_user("spare", "someone_else")
    assert accounts.get_user("spare") is not None


def test_non_admins_get_403_and_csrf_is_required(client):
    for user in ("rohan", "meera", "finance_user"):
        sign_in(client, user)
        assert client.get("/api/admin/users").status_code == 403
        assert add(client).status_code == 403
        assert client.delete("/api/admin/users/ananya").status_code == 403
        assert client.post("/api/admin/users/ananya/password", json={"password": password()}).status_code == 403
    assert accounts.get_user("ananya") is not None and accounts.get_user(NEW) is None
    sign_in(client, "admin")
    del client.headers["X-CSRF-Token"]
    assert add(client).status_code == 403
    assert client.delete("/api/admin/users/ananya").status_code == 403
    client.headers["X-CSRF-Token"] = "wrong"
    assert client.post("/api/me/password", json={"current_password": "x", "new_password": password()}).status_code == 403
    assert account_audit() == []


def test_change_own_password_keeps_this_session_only(client, caplog):
    caplog.set_level(logging.DEBUG)
    current = os.environ["RIGHTVIEW_DEMO_PASSWORD"]
    sign_in(client, "rohan")
    phone = TestClient(client.app)
    sign_in_as(phone, "rohan", current)
    new = password()
    wrong = client.post("/api/me/password", json={"current_password": "not-" + current, "new_password": new})
    assert wrong.status_code == 400 and wrong.json() == {"detail": "Your current password is not right."}
    short = client.post("/api/me/password", json={"current_password": current, "new_password": "x" * 11})
    assert short.status_code == 422
    assert accounts.check_password("rohan", current)
    response = client.post("/api/me/password", json={"current_password": current, "new_password": new})
    assert response.status_code == 200 and response.json() == {"status": "ok"}
    assert client.get("/api/me").status_code == 200
    assert phone.get("/api/me").status_code == 401
    assert accounts.check_password("rohan", new) and not accounts.check_password("rohan", current)
    assert account_audit() == [("rohan", "password_change", {"username": "rohan"})]
    assert new not in caplog.text and current not in caplog.text and new not in str(store.read_audit()[0])


def test_wrong_current_password_is_rate_limited(client):
    sign_in(client, "meera")
    body = {"current_password": "wrong-" + secrets.token_hex(4), "new_password": password()}
    for _ in range(5):
        assert client.post("/api/me/password", json=body).status_code == 400
    assert client.post("/api/me/password", json=body).status_code == 429


@pytest.mark.parametrize("operation, status, detail", [
    ("login", 401, "Invalid username or password"),
    ("change", 400, "Your current password is not right."),
])
def test_admin_reset_wins_after_old_password_check(client, monkeypatch, operation, status, detail):
    sign_in(client, "admin")
    employee = TestClient(client.app)
    current, reset, new = (password() for _ in range(3))
    assert add(client, secret=current).status_code == 201
    if operation == "change":
        sign_in_as(employee, NEW, current)
    check = accounts.bcrypt.checkpw

    def reset_after_check(value, hashed):
        valid = check(value, hashed)
        assert valid
        response = client.post(f"/api/admin/users/{NEW}/password", json={"password": reset})
        assert response.status_code == 200
        return valid

    with monkeypatch.context() as patch:
        patch.setattr(accounts.bcrypt, "checkpw", reset_after_check)
        if operation == "login":
            response = employee.post("/api/login", json={"username": NEW, "password": current})
        else:
            response = employee.post("/api/me/password", json={"current_password": current, "new_password": new})
    assert (response.status_code, response.json().get("detail")) == (status, detail)
    assert employee.get("/api/me").status_code == 401
    assert accounts.check_password(NEW, reset)
    assert [action for _, action, _ in account_audit()] == ["user_add", "password_reset"]


def test_admin_reset_keeps_only_the_browser_that_requested_it(client):
    sign_in(client, "admin")
    other = TestClient(client.app)
    sign_in(other, "admin")
    assert client.post("/api/admin/users/admin/password", json={"password": password()}).status_code == 200
    assert client.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401


def test_removing_a_user_named_in_the_rules_file_is_refused(client):
    sign_in(client, "admin")
    response = client.delete("/api/admin/users/rohan")
    assert response.status_code == 409
    assert response.json() == {"detail": "rohan is named in rules.yaml for: HR/Payslips/Rohan. "
                                          "Remove those grants and reload rules first."}
    assert accounts.get_user("rohan") is not None
    status = client.get("/api/admin/status").json()
    assert status["rules_valid"] is True
    assert access.may_read("rohan", "HR/Payslips/Rohan/x.pdf") and access.may_read("ananya", "Policies/x.pdf")
    assert account_audit() == []


def test_rules_file_on_disk_also_blocks_removal(client, tmp_path):
    sign_in(client, "admin")
    assert add(client).status_code == 201
    # Named only in the file on disk (not yet reloaded): a later reload would grant a re-used name.
    rules = tmp_path / "rules.yaml"
    rules.write_text(rules.read_text(encoding="utf-8") + f"\nProjects:\n  read: [user:{NEW}]\n", encoding="utf-8")
    response = client.delete(f"/api/admin/users/{NEW}")
    assert response.status_code == 409 and "for: Projects." in response.json()["detail"]
    assert accounts.get_user(NEW) is not None


def test_removed_user_leaves_app_folder_lists_and_a_new_account_does_not_inherit(client):
    sign_in(client, "admin")
    assert add(client).status_code == 201
    assert add(client, "lena", roles=["HR"]).status_code == 201
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "Projects", "readers": [NEW], "adders": ["lena"]}).status_code == 201
    sign_in(client, "admin")
    assert client.post("/api/admin/users/lena/password", json={"password": "Lena-pass-12345"}).status_code == 200
    lena = TestClient(client.app)
    sign_in_as(lena, "lena", "Lena-pass-12345")
    assert lena.post("/api/folders", json={"folder": "Lena Team", "readers": [NEW, "rohan"], "adders": []}).status_code == 201
    assert access.may_read(NEW, "Projects/x.pdf") and access.may_add("lena", "Projects")
    assert access.may_read(NEW, "Lena Team/x.pdf")

    assert client.delete(f"/api/admin/users/{NEW}").status_code == 200
    assert client.delete("/api/admin/users/lena").status_code == 200
    assert client.get("/api/admin/status").json()["rules_valid"] is True
    rules = {row["path"]: row for row in store.top_folder_rules()}
    assert rules["Projects"]["readers"] == ["meera"] and rules["Projects"]["adders"] == ["meera"]
    assert rules["Lena Team"]["readers"] == ["rohan"] and rules["Lena Team"]["adders"] == []
    assert rules["Lena Team"]["created_by"] == "lena (removed)"
    assert access.may_read("meera", "Projects/x.pdf") and access.may_read("rohan", "Lena Team/x.pdf")
    assert login(client, NEW).status_code == 401
    audit = [row for row in account_audit() if row[1] == "user_remove"]
    assert audit == [
        ("admin", "user_remove", {"username": NEW, "folders": [
            {"folder": "Lena Team", "reader": True, "adder": False, "creator": False},
            {"folder": "Projects", "reader": True, "adder": False, "creator": False}]}),
        ("admin", "user_remove", {"username": "lena", "folders": [
            {"folder": "Lena Team", "reader": True, "adder": True, "creator": True},
            {"folder": "Projects", "reader": True, "adder": True, "creator": False}]}),
    ]

    # The same usernames again: no read, add or creator rights in those folders.
    sign_in(client, "admin")
    assert add(client).status_code == 201
    assert add(client, "lena", roles=["HR"], secret="Lena-again-12345").status_code == 201
    for name in (NEW, "lena"):
        for folder in ("Projects", "Lena Team"):
            assert not access.may_read(name, f"{folder}/x.pdf") and not access.may_add(name, folder)
    assert access.created_by("Lena Team") == "lena (removed)"
    sign_in_as(lena, "lena", "Lena-again-12345")
    assert lena.get("/api/upload/folder-access", params={"folder": "Lena Team"}).status_code == 404
    assert lena.patch("/api/folders/Lena Team", json={"readers": ["lena"], "everyone": False, "adders": []}).status_code == 404
    # The admin can still edit it, and the removed creator is not put back on the lists.
    response = client.patch("/api/folders/Lena Team", json={"readers": ["rohan"], "everyone": False, "adders": []})
    assert response.status_code == 200
    assert response.json()["readers"] == ["rohan"] and response.json()["adders"] == []
    assert not access.may_read("lena", "Lena Team/x.pdf")


def test_failed_account_removal_changes_no_folder_lists(client, monkeypatch):
    sign_in(client, "admin")
    assert add(client).status_code == 201
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "Projects", "readers": [NEW], "adders": []}).status_code == 201
    sign_in(client, "admin")

    def refuse(username, removed_by):
        raise accounts.LastAdmin("You cannot remove the last admin.")

    monkeypatch.setattr(accounts, "remove_user", refuse)
    assert client.delete(f"/api/admin/users/{NEW}").status_code == 409
    assert store.top_folder_rules()[0]["readers"] == [NEW, "meera"]
    assert [row for row in account_audit() if row[1] == "user_remove"] == []


def override_for(file_id):
    return next(row["override"] for row in store.access_files() if row["file_id"] == file_id)


def _review_id():
    return next(row["id"] for row in store.ready_files() if row["name"].startswith("06_Performance_Review"))


def test_readding_a_name_cleans_up_after_interrupted_removal(client, monkeypatch):
    sign_in(client, "admin")
    secret = password()
    assert add(client, roles=["HR"], secret=secret).status_code == 201
    employee = TestClient(client.app)
    sign_in_as(employee, NEW, secret)
    assert employee.post("/api/folders", json={"folder": "Projects", "readers": ["rohan"], "adders": []}).status_code == 201
    review = _review_id()
    assert client.put(f"/api/admin/files/{review}/override", json={"grants": [f"user:{NEW}"]}).status_code == 200
    remove = accounts.remove_user

    def interrupt_after_account_commit(username, admin):
        remove(username, admin)
        raise RuntimeError("interrupted removal")

    with monkeypatch.context() as patch:
        patch.setattr(accounts, "remove_user", interrupt_after_account_commit)
        assert client.delete(f"/api/admin/users/{NEW}").status_code == 500
    assert accounts.get_user(NEW) is None
    assert store.top_folder_rules()[0]["created_by"] == NEW
    assert override_for(review) == [f"user:{NEW}"]
    assert [action for _, action, _ in account_audit()] == ["user_add"]

    assert add(client, roles=["HR"], secret=secret).status_code == 201
    assert store.top_folder_rules()[0]["readers"] == ["rohan"]
    assert store.top_folder_rules()[0]["adders"] == []
    assert access.created_by("Projects") == f"{NEW} (removed)"
    assert access.may_read("rohan", "Projects/x.pdf")
    assert not access.may_read(NEW, "Projects/x.pdf") and not access.may_add(NEW, "Projects")
    assert override_for(review) == []
    audit = account_audit()
    assert [action for _, action, _ in audit] == ["user_add", "user_remove", "user_add"]
    assert audit[1] == ("admin", "user_remove", {"username": NEW, "folders": [
        {"folder": "Projects", "reader": True, "adder": True, "creator": True}], "files": [
        {"file_id": review, "folder": "HR/Reviews", "name": "06_Performance_Review_2026_Rohan_Mehta.pdf",
         "removed": f"user:{NEW}"}]})


def test_removed_user_leaves_file_overrides_and_a_readded_name_gets_nothing(client, loaded):
    sign_in(client, "admin")
    secret = password()
    assert add(client, "kiran", secret=secret).status_code == 201
    review = _review_id()
    path = "HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf"
    assert client.put(f"/api/admin/files/{review}/override",
                      json={"grants": ["role:HR", "user:kiran"]}).status_code == 200
    assert access.may_read("kiran", path, ["role:HR", "user:kiran"])
    found = search_module.search("kiran", "performance review 2026 Rohan Mehta", loaded, limit=100)
    assert any(hit["file_id"] == review for hit in found)

    assert client.delete("/api/admin/users/kiran").status_code == 200
    assert override_for(review) == ["role:HR"]
    removal = [row for row in account_audit() if row[1] == "user_remove"]
    assert removal == [("admin", "user_remove", {"username": "kiran", "files": [
        {"file_id": review, "folder": "HR/Reviews", "name": path.rsplit("/", 1)[1], "removed": "user:kiran"}]})]

    assert add(client, "kiran", secret=secret).status_code == 201
    kiran = TestClient(client.app)
    sign_in_as(kiran, "kiran", secret)
    hits = kiran.post("/api/search", json={"question": "performance review 2026 Rohan Mehta"}).json()["results"]
    assert all(hit["file_id"] != review for hit in hits)
    found = search_module.search("kiran", "performance review 2026 Rohan Mehta", loaded, limit=100)
    assert all(hit["file_id"] != review for hit in found)
    assert access.may_read("meera", path, override_for(review))


def test_removing_the_last_account_with_a_role_a_file_override_grants_is_refused(client, loaded):
    sign_in(client, "admin")
    assert add(client, "zed", roles=["Custom9"]).status_code == 201
    review = _review_id()
    path = "HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf"
    assert client.put(f"/api/admin/files/{review}/override", json={"grants": ["role:Custom9"]}).status_code == 200
    response = client.delete("/api/admin/users/zed")
    assert response.status_code == 409
    assert response.json() == {"detail": f"zed is the last account with role:Custom9, which file overrides grant "
                                         f"for: {path}. Change those overrides first."}
    assert accounts.get_user("zed") is not None and override_for(review) == ["role:Custom9"]
    assert [row for row in account_audit() if row[1] == "user_remove"] == []
    # With a second holder of the role, or once the override no longer names it, removal works.
    assert add(client, "zed2", roles=["Custom9"]).status_code == 201
    assert client.delete("/api/admin/users/zed").status_code == 200
    assert client.put(f"/api/admin/files/{review}/override", json={"grants": ["role:HR"]}).status_code == 200
    assert client.delete("/api/admin/users/zed2").status_code == 200
    # Built-in roles never block (another account may get them later by design).
    assert add(client, "temp", roles=["Finance"]).status_code == 201
    assert client.put(f"/api/admin/files/{review}/override", json={"grants": ["role:Finance"]}).status_code == 200
    assert client.delete("/api/admin/users/temp").status_code == 200


def test_override_left_empty_by_a_removal_reads_for_nobody(client, loaded):
    sign_in(client, "admin")
    assert add(client, "kiran").status_code == 201
    review = _review_id()
    path = "HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf"
    assert client.put(f"/api/admin/files/{review}/override", json={"grants": ["user:kiran"]}).status_code == 200
    assert not access.may_read("meera", path, override_for(review))

    assert client.delete("/api/admin/users/kiran").status_code == 200
    # The override stays, empty: no one may read the file, never "back to the folder rule" or everyone.
    assert override_for(review) == []
    for name in ("meera", "rohan", "ananya", "finance_user"):
        assert not access.may_read(name, path, override_for(review))
    found = search_module.search("meera", "performance review 2026 Rohan Mehta", loaded, limit=100)
    assert all(hit["file_id"] != review for hit in found)
    row = next(row for row in client.get("/api/admin/access-map").json()["files"] if row["file_id"] == review)
    assert row["override"] == [] and row["readers"] == []


def test_removing_the_last_account_with_a_role_the_rules_file_names_is_refused(client, tmp_path):
    sign_in(client, "admin")
    rules = tmp_path / "rules.yaml"
    rules.write_text(rules.read_text(encoding="utf-8") + "\nLegal:\n  read: [role:Legal]\n", encoding="utf-8")
    assert add(client, "lex", roles=["Employee", "Legal"]).status_code == 201
    assert client.post("/api/admin/rules/reload").status_code == 200
    assert client.get("/api/admin/status").json()["rules_valid"] is True
    assert access.may_read("lex", "Legal/x.pdf")

    response = client.delete("/api/admin/users/lex")
    assert response.status_code == 409
    assert response.json() == {"detail": "lex is the last account with role:Legal, which rules.yaml grants for: "
                                          "Legal. Remove those grants and reload rules first."}
    assert accounts.get_user("lex") is not None
    assert client.get("/api/admin/status").json()["rules_valid"] is True
    assert access.may_read("lex", "Legal/x.pdf") and access.may_read("ananya", "Policies/x.pdf")
    assert [row for row in account_audit() if row[1] == "user_remove"] == []

    # Another account with the role: removing one of them is fine, and rules stay valid.
    assert add(client, "lex2", roles=["Legal"]).status_code == 201
    assert client.delete("/api/admin/users/lex").status_code == 200
    assert client.get("/api/admin/status").json()["rules_valid"] is True
    assert access.may_read("lex2", "Legal/x.pdf") and access.may_read("ananya", "Policies/x.pdf")


def test_role_named_only_in_the_file_on_disk_also_blocks_removal(client, tmp_path):
    sign_in(client, "admin")
    assert add(client, "lex", roles=["Legal"]).status_code == 201
    rules = tmp_path / "rules.yaml"
    rules.write_text(rules.read_text(encoding="utf-8") + "\nLegal:\n  read: [role:Legal]\n"
                     "Legal/Contracts:\n  add: [role:Legal, user:lex]\n", encoding="utf-8")
    response = client.delete("/api/admin/users/lex")
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "lex is named in rules.yaml for: Legal/Contracts. lex is the last account with role:Legal, which "
        "rules.yaml grants for: Legal, Legal/Contracts. Remove those grants and reload rules first.")
    assert accounts.get_user("lex") is not None
    # Built-in roles never block: removing an HR account while another is HR, or the last Employee-only one.
    assert add(client, "temp", roles=["Employee"]).status_code == 201
    assert client.delete("/api/admin/users/temp").status_code == 200


def test_username_rule_message_and_demo_names(client):
    sign_in(client, "admin")
    assert add(client, "a..b").json() == {"detail": "Usernames use 2 to 32 lowercase letters, digits, _, . or -, "
                                                    "start with a letter or digit and have no two dots in a row."}
    for name in ("meera", "rohan", "ananya", "finance_user", "admin"):
        assert accounts.get_user(name) is not None
    for name in ("k2", "9lives", "kiran.n-1", "a.b_c-d"):
        assert add(client, name).status_code == 201
    for name in ("..", ".x", "a..b"):
        with pytest.raises(ValueError, match="Invalid username"):
            accounts.create_user(name, password(), ["Employee"], None)
