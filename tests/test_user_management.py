"""Admin user management and changing your own password (D83)."""
import logging
import os
import secrets

import pytest
from fastapi.testclient import TestClient

from rightview import access, accounts, store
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


def test_removing_a_user_named_in_the_rules_file_marks_rules_invalid(client):
    sign_in(client, "admin")
    assert client.delete("/api/admin/users/rohan").status_code == 200
    status = client.get("/api/admin/status").json()
    assert status["rules_valid"] is False and "user:rohan" in status["rules_error"]
    assert client.get("/api/admin/users").status_code == 200
    assert not access.may_read("ananya", "Policies/x.pdf")
    assert SETTINGS.read_text(encoding="utf-8").count("user:rohan") == 1


def test_removed_user_drops_out_of_app_folder_lists(client):
    sign_in(client, "admin")
    assert add(client).status_code == 201
    sign_in(client, "meera")
    assert client.post("/api/folders", json={"folder": "Projects", "readers": [NEW], "adders": []}).status_code == 201
    assert access.may_read(NEW, "Projects/x.pdf")
    sign_in(client, "admin")
    assert client.delete(f"/api/admin/users/{NEW}").status_code == 200
    assert client.get("/api/admin/status").json()["rules_valid"] is True
    assert not access.may_read(NEW, "Projects/x.pdf")
    assert store.top_folder_rules()[0]["readers"] == [NEW, "meera"]
    assert access.may_read("meera", "Projects/x.pdf")
    assert login(client, NEW).status_code == 401
