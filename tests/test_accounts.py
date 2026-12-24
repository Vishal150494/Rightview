import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from rightview import accounts, store
from rightview.embeddings import FakeEmbedder
from scripts import setup_demo


def test_failure_report_keeps_credentials_private(credentials, tmp_path):
    shutil.copyfile(Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    (tmp_path / "test_failure.py").write_text("""
import os
import pytest

@pytest.fixture(autouse=True)
def known_random_value(monkeypatch):
    monkeypatch.setattr("secrets.token_urlsafe", lambda *args: os.environ["PROBE_PASSWORD"])

def test_password(credentials):
    found = bool(os.environ["RIGHTVIEW_DEMO_PASSWORD"])
    assert not found, "deliberate password check"
""", encoding="utf-8")
    safe = _report_is_private(tmp_path)
    assert safe, "Expected one failed password check with no credential in the report"


def _report_is_private(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--showlocals", "test_failure.py"],
        cwd=tmp_path, env=dict(os.environ, PROBE_PASSWORD=os.environ["RIGHTVIEW_DEMO_PASSWORD"]),
        capture_output=True, text=True, timeout=30,
    )
    return (result.returncode == 1 and "1 failed" in result.stdout
            and "AssertionError" in result.stdout and "in test_password" in result.stdout
            and os.environ["RIGHTVIEW_DEMO_PASSWORD"] not in result.stdout + result.stderr)


def test_accounts_and_storage(credentials, monkeypatch):
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan",
                         full_name="Rohan Mehta")
    profile = {"roles": ["Employee"], "employee_folder": "Rohan", "full_name": "Rohan Mehta"}
    assert accounts.get_user("rohan") == profile
    assert accounts.all_users() == {"rohan": profile}
    path = store.data_dir() / "accounts.sqlite3"
    found = os.environ["RIGHTVIEW_DEMO_PASSWORD"].encode() in path.read_bytes()
    assert not found, "Plain password found in accounts database"
    with closing(sqlite3.connect(path)) as db:
        bcrypt_prefix = db.execute("SELECT substr(password_hash, 1, 4) FROM users").fetchone()[0] == b"$2b$"
        assert bcrypt_prefix, "Expected a bcrypt hash"
    monkeypatch.setenv("TEST_REPLACEMENT_PASSWORD", secrets.token_urlsafe())
    accounts.set_password("rohan", os.environ["TEST_REPLACEMENT_PASSWORD"])
    updated = accounts.check_password("rohan", os.environ["TEST_REPLACEMENT_PASSWORD"])
    old_valid = accounts.check_password("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"])
    assert updated and not old_valid, "Password change failed"


def test_existing_accounts_gain_full_name(credentials):
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan")
    path = store.data_dir() / "accounts.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE users DROP COLUMN full_name")
    profile = {"roles": ["Employee"], "employee_folder": "Rohan", "full_name": None}
    assert accounts.all_users() == {"rohan": profile}
    assert accounts.get_user("rohan") == profile
    assert accounts.check_password("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"])


def test_duplicate_username_keeps_original_account(credentials):
    password = os.environ["RIGHTVIEW_DEMO_PASSWORD"]
    accounts.create_user("rohan", password, ["Employee"], "Rohan")
    with pytest.raises(accounts.AccountsError, match="^Username already exists$"):
        accounts.create_user("rohan", password, ["Admin"], None, update=False)
    assert accounts.get_user("rohan") == {"roles": ["Employee"], "employee_folder": "Rohan", "full_name": None}


def test_validation(credentials, monkeypatch):
    for size in (7, 73):
        with pytest.raises(ValueError):
            accounts.create_user("rohan", secrets.token_hex(40)[:size], ["Employee"], None)
    with pytest.raises(ValueError, match="Admin must be the only role"):
        accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["HR", "Admin"], None)
    for name, roles in [("Upper", ["HR"]), ("a/b", ["HR"]), ("a b", ["HR"]), ("a", []), ("a", ["9unknown"]),
                        ("a", ["HR", "HR"]), ("a", ["role:HR"]), ("a", [""])]:
        with pytest.raises(ValueError):
            accounts.create_user(name, os.environ["RIGHTVIEW_DEMO_PASSWORD"], roles, None)
    monkeypatch.setenv("RIGHTVIEW_DEMO_PASSWORD", secrets.token_hex(36))
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], None)
    valid = accounts.check_password("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"])
    truncated = accounts.check_password("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"] + secrets.token_hex(1))
    assert valid and not truncated, "Expected the full 72-byte password only"
    with pytest.raises(ValueError):
        accounts.set_password("rohan", secrets.token_hex(35) + "€")


def test_only_digest_stored_and_expired_rows_removed(credentials, monkeypatch):
    accounts.create_user("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"], ["Employee"], "Rohan")
    monkeypatch.setattr(accounts, "time", lambda: 100)
    checked = accounts.verified_password_hash("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"])
    cookie, csrf = accounts.create_session("rohan", checked)
    raw_id = cookie.split(".")[0].encode()
    path = store.data_dir() / "accounts.sqlite3"
    found = raw_id in path.read_bytes()
    assert not found, "Raw session ID found in accounts database"
    with closing(sqlite3.connect(path)) as db:
        stored = db.execute("SELECT count(*) FROM sessions WHERE id_hash = ?",
                            (sha256(raw_id).hexdigest(),)).fetchone() == (1,)
        assert stored, "Session digest missing"
        matches = accounts.get_session(cookie) == {"username": "rohan", "csrf_token": csrf}
        assert matches, "Session identity mismatch"
        monkeypatch.setattr(accounts, "time", lambda: 100 + 12 * 3600)
        assert accounts.get_session(cookie) is None
        accounts.delete_expired_sessions()
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)


def test_demo_requires_password_and_updates_existing_users(credentials, monkeypatch, capsys):
    monkeypatch.delenv("RIGHTVIEW_DEMO_PASSWORD")
    with pytest.raises(SystemExit):
        setup_demo.main(["--embedder", "fake"])
    assert "RIGHTVIEW_DEMO_PASSWORD" in capsys.readouterr().err
    accounts.create_user("rohan", secrets.token_urlsafe(), ["Admin"], None)
    monkeypatch.setenv("RIGHTVIEW_DEMO_PASSWORD", secrets.token_urlsafe())
    setup_demo.setup(FakeEmbedder())
    valid = accounts.check_password("rohan", os.environ["RIGHTVIEW_DEMO_PASSWORD"])
    assert valid, "Demo password was not updated"
    users = accounts.all_users()
    assert users["rohan"]["roles"] == ["Employee"] and users["rohan"]["employee_folder"] == "Rohan"
    assert {name: profile["full_name"] for name, profile in users.items()} == {
        "admin": None, "finance_user": None, "rohan": "Rohan Mehta",
        "ananya": "Ananya Rao", "meera": "Meera Iyer",
    }
