from pathlib import Path

import yaml

from .lock import locked


class SettingsError(ValueError):
    pass


class OverrideGrantError(ValueError):
    pass


class _RulesLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        # PyYAML otherwise silently keeps the last occurrence of a key.
        mapping = {}
        for key, value in self.construct_pairs(node, deep=deep):
            if not isinstance(key, str):
                raise SettingsError("Folder and permission names must be strings")
            if key in mapping:
                raise SettingsError(f"Duplicate key: {key}")
            mapping[key] = value
        return mapping


ROLES = {"Employee", "HR", "Finance", "Management", "Admin"}
_rules = {}
_grant_rules = {}
_users = {}


def _parts(path):
    parts = tuple(path.replace("\\", "/").split("/"))
    if any(part in ("", ".", "..") or ":" in part or "\x00" in part for part in parts):
        return ()
    return parts


def personal_owner(path):
    parts = _parts(path)
    if len(parts) >= 4 and parts[:2] == ("HR", "Payslips"):
        return parts[2]
    return None


def _members(grants, folder, users):
    allowed = set()
    for grant in grants:
        if not isinstance(grant, str):
            raise SettingsError("Each grant must be a string")
        kind, _, name = grant.partition(":")
        if grant == "everyone":
            allowed.update(user for user, info in users.items() if "Admin" not in info["roles"])
        elif kind == "role" and name in ROLES:
            if name == "Admin":
                raise SettingsError(f"Invalid grant: {grant}")
            allowed.update(user for user, info in users.items() if name in info["roles"])
        elif kind == "user" and name in users:
            if "Admin" in users[name]["roles"]:
                raise SettingsError(f"Invalid grant: {grant}")
            if folder[:2] == ("HR", "Payslips") and len(folder) >= 3:
                if users[name].get("employee_folder") != folder[2]:
                    raise SettingsError(f"{name} does not match payslip folder {folder[2]}")
            allowed.add(name)
        else:
            raise SettingsError(f"Unknown grant: {grant}")
    return allowed


@locked
def load_rules(settings, users):
    global _rules, _grant_rules, _users
    # Deny access until the entire replacement has passed validation.
    _rules = {}
    _grant_rules = {}
    _users = {}
    try:
        document = yaml.load(Path(settings).read_text(encoding="utf-8"), Loader=_RulesLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise SettingsError(f"Cannot load YAML settings: {error}") from error
    if not isinstance(document, dict):
        raise SettingsError("Expected a mapping of folders to permissions")
    if any("Admin" in info["roles"] and len(info["roles"]) != 1 for info in users.values()):
        raise SettingsError("Admin must be the only role")

    rules = {}
    raw = {}
    for path, permissions in document.items():
        folder = _parts(path.rstrip("/\\"))
        if not folder:
            raise SettingsError(f"Invalid folder: {path}")
        if folder in rules:
            raise SettingsError(f"Duplicate folder: {path}")
        if not isinstance(permissions, dict):
            raise SettingsError(f"Expected permissions for {path}")
        rules[folder] = {}
        raw[folder] = {}
        for permission, grants in permissions.items():
            if permission not in ("read", "add") or not isinstance(grants, list):
                raise SettingsError(f"Expected a read or add list in {path}: {permission}")
            rules[folder][permission] = _members(grants, folder, users)
            raw[folder][permission] = list(grants)
    _rules = rules
    _grant_rules = raw
    _users = {name: {"roles": tuple(info["roles"]),
                     "employee_folder": info.get("employee_folder")}
              for name, info in users.items()}


def _allowed(rules, username, path, permission):
    parts = _parts(path.rstrip("/\\") if permission == "add" else path)
    if not parts:
        return False
    folder = parts[:-1] if permission == "read" else parts
    while folder:
        permissions = rules.get(folder, {})
        if permission in permissions:
            return username in permissions[permission]
        folder = folder[:-1]
    return False


def is_admin(username):
    return "Admin" in _users.get(username, {}).get("roles", ())


def users_snapshot():
    return [{"username": name, "roles": list(_users[name]["roles"]),
             "employee_folder": _users[name]["employee_folder"]}
            for name in sorted(_users)]


@locked
def invalidate_rules():
    global _rules, _grant_rules, _users
    _rules = {}
    _grant_rules = {}
    _users = {}


def rule_folders():
    return ["/".join(folder) for folder in _rules]


def rule_for(folder, permission):
    parts = _parts(folder)
    while parts:
        if permission in _rules.get(parts, {}):
            return ("/".join(parts), list(_grant_rules[parts][permission]),
                    sorted(_rules[parts][permission]))
        parts = parts[:-1]
    return None, [], []


def validate_override(grants, path):
    if not isinstance(grants, list) or len(grants) > 50:
        raise OverrideGrantError("Expected a grant list with at most 50 entries")
    seen = set()
    folder = _parts(path)[:-1]
    for grant in grants:
        if not isinstance(grant, str):
            raise OverrideGrantError("Invalid grant: expected a string")
        if grant in seen:
            raise OverrideGrantError(f"Duplicate grant: {grant}")
        seen.add(grant)
        kind, _, name = grant.partition(":")
        if kind == "role" and name == "Admin" or kind == "user" and is_admin(name):
            raise OverrideGrantError(f"Invalid grant: {grant}")
        try:
            _members([grant], folder, _users)
        except SettingsError as error:
            raise OverrideGrantError(f"Invalid grant {grant}: {error}") from None


def _override_allows(username, path, grants):
    user = _users.get(username)
    if user is None or not _parts(path):
        return False
    owner = personal_owner(path)
    for grant in grants:
        kind, _, name = grant.partition(":")
        if grant == "everyone" or (kind == "role" and name in user["roles"]):
            return True
        if kind == "user" and name == username and (owner is None or owner == user["employee_folder"]):
            return True
    return False


def has_read_grant(username, overrides=()):
    if is_admin(username):
        return False
    return (any(username in rule.get("read", ()) for rule in _rules.values())
            or any(may_read(username, path, grants) for path, grants in overrides))


def may_read(username, file, override=None):
    if is_admin(username):
        return False
    folder_allowed = _allowed(_rules, username, file, "read")
    if override is None:
        return folder_allowed
    return _override_allows(username, file, override) and (not is_admin(username) or folder_allowed)


def may_add(username, folder):
    if is_admin(username):
        return False
    return _allowed(_rules, username, folder, "add")


def may_move(username, source, destination):
    if is_admin(username):
        return False
    rules = _rules
    return all(
        _allowed(rules, username, folder, "add") for folder in (source, destination)
    )
