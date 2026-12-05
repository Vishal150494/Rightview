from pathlib import Path

import yaml

from .lock import locked


class SettingsError(ValueError):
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
            allowed.update(users)
        elif kind == "role" and name in ROLES:
            allowed.update(user for user, info in users.items() if name in info["roles"])
        elif kind == "user" and name in users:
            if folder[:2] == ("HR", "Payslips") and len(folder) >= 3:
                if users[name].get("employee_folder") != folder[2]:
                    raise SettingsError(f"{name} does not match payslip folder {folder[2]}")
            allowed.add(name)
        else:
            raise SettingsError(f"Unknown grant: {grant}")
    return allowed


@locked
def load_rules(settings, users):
    global _rules
    # Deny access until the entire replacement has passed validation.
    _rules = {}
    try:
        document = yaml.load(Path(settings).read_text(encoding="utf-8"), Loader=_RulesLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise SettingsError(f"Cannot load YAML settings: {error}") from error
    if not isinstance(document, dict):
        raise SettingsError("Expected a mapping of folders to permissions")

    rules = {}
    for path, permissions in document.items():
        folder = _parts(path.rstrip("/\\"))
        if not folder:
            raise SettingsError(f"Invalid folder: {path}")
        if folder in rules:
            raise SettingsError(f"Duplicate folder: {path}")
        if not isinstance(permissions, dict):
            raise SettingsError(f"Expected permissions for {path}")
        rules[folder] = {}
        for permission, grants in permissions.items():
            if permission not in ("read", "add") or not isinstance(grants, list):
                raise SettingsError(f"Expected a read or add list in {path}: {permission}")
            rules[folder][permission] = _members(grants, folder, users)
    _rules = rules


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


def has_read_grant(username):
    return any(username in rule.get("read", ()) for rule in _rules.values())


def may_read(username, file):
    return _allowed(_rules, username, file, "read")


def may_add(username, folder):
    return _allowed(_rules, username, folder, "add")


def may_move(username, source, destination):
    rules = _rules
    return all(
        _allowed(rules, username, folder, "add") for folder in (source, destination)
    )
