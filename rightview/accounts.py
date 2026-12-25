import hmac
import json
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256
from time import time

import bcrypt
from itsdangerous import BadSignature, Signer

from . import access, store
from .settings import session_secret


# One unreachable credential per process keeps unknown-user checks equally expensive.
_DUMMY = bcrypt.hashpw(secrets.token_bytes(32), bcrypt.gensalt())


class AccountsError(ValueError):
    pass


class LastAdmin(AccountsError):
    pass


ROLE_NAME = "[A-Za-z][A-Za-z0-9 _-]{0,31}"


@contextmanager
def _database():
    root = store.data_dir()
    root.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(root / "accounts.sqlite3")) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY, password_hash BLOB NOT NULL,
                roles TEXT NOT NULL, employee_folder TEXT, created REAL NOT NULL, full_name TEXT)""")
            if not any(row[1] == "full_name" for row in db.execute("PRAGMA table_info(users)")):
                db.execute("BEGIN IMMEDIATE")
                if not any(row[1] == "full_name" for row in db.execute("PRAGMA table_info(users)")):
                    db.execute("ALTER TABLE users ADD COLUMN full_name TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                id_hash TEXT PRIMARY KEY, username TEXT NOT NULL,
                csrf_token TEXT NOT NULL, expires REAL NOT NULL)""")
            yield db
    except sqlite3.IntegrityError:
        raise AccountsError("Username already exists") from None
    except sqlite3.OperationalError:
        raise AccountsError("Accounts database could not be opened") from None
    except sqlite3.DatabaseError:
        raise AccountsError("Invalid accounts database") from None


def _password_bytes(password):
    data = password.encode("utf-8")
    if not 8 <= len(data) <= 72:
        raise ValueError("Password must be 8 to 72 UTF-8 bytes")
    return data


def create_user(username, password, roles, employee_folder, *, full_name=None, update=False):
    if not re.fullmatch("[a-z0-9][a-z0-9_.-]*", username) or ".." in username:
        raise ValueError("Invalid username")
    # Roles beyond the built-in ones are allowed so rules can name them (D83).
    if (not isinstance(roles, list) or not roles or len(set(roles)) != len(roles)
            or not all(isinstance(role, str) and re.fullmatch(ROLE_NAME, role) for role in roles)):
        raise ValueError("Invalid roles")
    if "Admin" in roles and len(roles) > 1:
        raise ValueError("Admin must be the only role")
    hashed = bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt())
    sql = """INSERT INTO users (username, password_hash, roles, employee_folder, created, full_name)
             VALUES (?, ?, ?, ?, ?, ?)"""
    if update:
        sql += """ ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash,
                   roles=excluded.roles, employee_folder=excluded.employee_folder, full_name=excluded.full_name"""
    with _database() as db:
        db.execute(sql, (username, hashed, json.dumps(roles), employee_folder, time(), full_name))
        if update:
            db.execute("DELETE FROM sessions WHERE username=?", (username,))


def set_password(username, password, *, keep_session=None, checked_hash=None):
    """Set a password and end the account's sessions, except keep_session (a signed cookie) if given."""
    hashed = bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt())
    keep = _session_key(keep_session) if keep_session else None
    with _database() as db:
        result = db.execute("""UPDATE users SET password_hash=?
                               WHERE username=? AND (? IS NULL OR password_hash=?)""",
                            (hashed, username, checked_hash, checked_hash))
        if not result.rowcount:
            if checked_hash is not None:
                return False
            raise ValueError("Unknown user")
        db.execute("DELETE FROM sessions WHERE username=? AND id_hash IS NOT ?", (username, keep))
        return True


def remove_user(username, removed_by):
    """Delete an account and all its sessions. Refuse removing yourself or the last admin."""
    if username == removed_by:
        raise LastAdmin("You cannot remove your own account.")
    with _database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT roles FROM users WHERE username=?", (username,)).fetchone()
        if row is None:
            raise ValueError("Unknown user")
        if "Admin" in json.loads(row[0]):
            admins = sum("Admin" in json.loads(roles) for (roles,) in db.execute("SELECT roles FROM users"))
            if admins <= 1:
                raise LastAdmin("You cannot remove the last admin.")
        db.execute("DELETE FROM sessions WHERE username=?", (username,))
        db.execute("DELETE FROM users WHERE username=?", (username,))


def get_user(username):
    with _database() as db:
        row = db.execute("SELECT roles, employee_folder, full_name FROM users WHERE username=?",
                         (username,)).fetchone()
    if row is None:
        return None
    return {"roles": json.loads(row[0]), "employee_folder": row[1], "full_name": row[2]}


def account_created(username):
    with _database() as db:
        row = db.execute("SELECT created FROM users WHERE username=?", (username,)).fetchone()
    return row[0] if row is not None else None


def all_users():
    with _database() as db:
        return {
            name: {"roles": json.loads(roles), "employee_folder": folder, "full_name": full_name}
            for name, roles, folder, full_name
            in db.execute("SELECT username, roles, employee_folder, full_name FROM users")
        }


def check_password(username, password):
    return verified_password_hash(username, password) is not None


def verified_password_hash(username, password):
    try:
        data = _password_bytes(password)
    except ValueError:
        bcrypt.checkpw(secrets.token_bytes(32), _DUMMY)
        return None
    with _database() as db:
        row = db.execute("SELECT password_hash FROM users WHERE username=?", (username,)).fetchone()
    if bcrypt.checkpw(data, row[0] if row else _DUMMY) and row is not None:
        return row[0]
    return None


def create_session(username, checked_hash):
    raw = secrets.token_urlsafe(32).encode("ascii")
    cookie = Signer(session_secret()).sign(raw).decode("ascii")
    csrf = secrets.token_urlsafe(32)
    with _database() as db:
        result = db.execute("""INSERT INTO sessions
                               SELECT ?, username, ?, ? FROM users WHERE username=? AND password_hash=?""",
                            (sha256(raw).hexdigest(), csrf, time() + 12 * 3600, username, checked_hash))
        if not result.rowcount:
            return None
    return cookie, csrf


def _session_key(cookie):
    if not cookie or not cookie.isascii():
        return None
    signer = Signer(session_secret())
    try:
        raw = signer.unsign(cookie)
    except BadSignature:
        return None
    # Reject alternate base64 spellings of the same signature.
    if not hmac.compare_digest(signer.sign(raw), cookie.encode("ascii")):
        return None
    return sha256(raw).hexdigest()


def get_session(signed_cookie):
    key = _session_key(signed_cookie)
    if key is None:
        return None
    with _database() as db:
        row = db.execute("SELECT username, csrf_token FROM sessions WHERE id_hash=? AND expires>?",
                         (key, time())).fetchone()
    if row is None:
        return None
    return {"username": row[0], "csrf_token": row[1]}


def delete_session(signed_cookie):
    with _database() as db:
        db.execute("DELETE FROM sessions WHERE id_hash=?", (_session_key(signed_cookie),))


def delete_expired_sessions():
    with _database() as db:
        db.execute("DELETE FROM sessions WHERE expires<=?", (time(),))
