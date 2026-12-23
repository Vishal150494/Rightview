from pathlib import Path
from unicodedata import category, normalize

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
# Validated folder_rules.yaml grants, and top-level folder rules created in the app (D82).
_yaml_grants = {}
_catalog_rows = ()
_created_by = {}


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
        elif kind == "role" and (name in ROLES or any(name in info["roles"] for info in users.values())):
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


def folder_key(name):
    """Compare top-level folder names the way people read them: case and width folded."""
    return normalize("NFKC", name).strip().casefold()


def lookalike_key(name):
    """Main folder names that read alike share a key: case, accents, spaces, signs, I/l/1/i and O/0."""
    plain = "".join(c for c in normalize("NFKD", normalize("NFKC", name)) if not "\u0300" <= c <= "\u036f")
    kept = "".join(c for c in plain.casefold() if category(c)[0] in "LMN")
    return kept.translate(str.maketrans("i1\u01310", "lllo"))


def _catalog_members(grants, users):
    members = set()
    for grant in grants:
        if grant == "everyone":
            members.update(user for user, info in users.items() if "Admin" not in info["roles"])
        elif grant.startswith("user:"):
            name = grant[5:]
            # A removed account simply drops out; the stored rule is not edited (D83).
            if name in users and "Admin" not in users[name]["roles"]:
                members.add(name)
    return members


def _build(yaml_grants, catalog_rows, users):
    rules = {folder: {permission: _members(grants, folder, users) for permission, grants in permissions.items()}
             for folder, permissions in yaml_grants.items()}
    raw = {folder: {permission: list(grants) for permission, grants in permissions.items()}
           for folder, permissions in yaml_grants.items()}
    # The rules file wins: an app-created rule may only name a single top-level folder
    # that no rule in the file starts with, compared case-insensitively.
    taken = {folder_key(folder[0]) for folder in yaml_grants}
    created_by = {}
    for row in catalog_rows:
        folder = _parts(row["path"])
        if len(folder) != 1 or folder_key(folder[0]) in taken:
            continue
        taken.add(folder_key(folder[0]))
        # Everyone who may add may also read (D82 fix-up): a file you may add to a folder and
        # then move, replace or delete is a file you could read. Rows stored before that rule
        # are treated the same way here.
        readers = sorted(set(row["readers"]) | set(row["adders"]))
        read = ["everyone"] if row["everyone"] else [f"user:{name}" for name in readers]
        add = [f"user:{name}" for name in row["adders"]]
        rules[folder] = {"read": _catalog_members(read, users), "add": _catalog_members(add, users)}
        raw[folder] = {"read": read, "add": add}
        created_by[folder] = row["created_by"]
    return rules, raw, created_by


def _apply(yaml_grants, catalog_rows, users):
    global _rules, _grant_rules, _users, _yaml_grants, _catalog_rows, _created_by
    # Deny access until the entire replacement has passed validation.
    _rules = {}
    _grant_rules = {}
    _users = {}
    _yaml_grants = {}
    _catalog_rows = ()
    _created_by = {}
    if any("Admin" in info["roles"] and len(info["roles"]) != 1 for info in users.values()):
        raise SettingsError("Admin must be the only role")
    rules, raw, created_by = _build(yaml_grants, catalog_rows, users)
    _rules = rules
    _grant_rules = raw
    _created_by = created_by
    _yaml_grants = yaml_grants
    _catalog_rows = tuple(catalog_rows)
    _users = {name: {"roles": tuple(info["roles"]),
                     "employee_folder": info.get("employee_folder"),
                     "full_name": info.get("full_name")}
              for name, info in users.items()}


@locked
def load_rules(settings, users, catalog=()):
    global _rules, _grant_rules, _users, _yaml_grants, _catalog_rows, _created_by
    _rules = {}
    _grant_rules = {}
    _users = {}
    _yaml_grants = {}
    _catalog_rows = ()
    _created_by = {}
    try:
        document = yaml.load(Path(settings).read_text(encoding="utf-8"), Loader=_RulesLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise SettingsError(f"Cannot load YAML settings: {error}") from error
    if not isinstance(document, dict):
        raise SettingsError("Expected a mapping of folders to permissions")

    raw = {}
    for path, permissions in document.items():
        folder = _parts(path.rstrip("/\\"))
        if not folder:
            raise SettingsError(f"Invalid folder: {path}")
        if folder in raw:
            raise SettingsError(f"Duplicate folder: {path}")
        if not isinstance(permissions, dict):
            raise SettingsError(f"Expected permissions for {path}")
        raw[folder] = {}
        for permission, grants in permissions.items():
            if permission not in ("read", "add") or not isinstance(grants, list):
                raise SettingsError(f"Expected a read or add list in {path}: {permission}")
            raw[folder][permission] = list(grants)
    _apply(raw, catalog, users)


@locked
def set_catalog_rules(catalog):
    """Replace the app-created top-level folder rules; the rules file stays as loaded."""
    _apply(_yaml_grants, catalog, {name: dict(info, roles=list(info["roles"])) for name, info in _users.items()})


@locked
def set_users(users):
    """Recompute every rule for a changed set of accounts, without re-reading the rules file."""
    _apply(_yaml_grants, _catalog_rows, users)


def rule_roles():
    """Role names the loaded rules file grants to."""
    return {grant[5:] for permissions in _yaml_grants.values() for grants in permissions.values()
            for grant in grants if isinstance(grant, str) and grant.startswith("role:")}


def created_by(folder):
    return _created_by.get(_parts(folder))


def _grant_folders(settings):
    """(folder, grant) pairs from the loaded rules file and, if given, the file on disk."""
    pairs = {(folder, grant) for folder, permissions in _yaml_grants.items()
             for grants in permissions.values() for grant in grants if isinstance(grant, str)}
    if settings is not None:
        try:
            document = yaml.load(Path(settings).read_text(encoding="utf-8"), Loader=_RulesLoader)
        except (OSError, UnicodeError, yaml.YAMLError, SettingsError):
            document = None
        if isinstance(document, dict):
            for path, permissions in document.items():
                folder = _parts(path.rstrip("/\\")) if isinstance(path, str) else ()
                if folder and isinstance(permissions, dict):
                    pairs.update((folder, grant) for grants in permissions.values() if isinstance(grants, list)
                                 for grant in grants if isinstance(grant, str))
    return pairs


def lost_role_grants(username, users):
    """role:{name} grants that no account would hold after removing username (built-in roles excluded)."""
    others = {role for name, info in users.items() if name != username for role in info["roles"]}
    return {f"role:{role}" for role in users.get(username, {}).get("roles", ())
            if role not in ROLES and role not in others}


def rules_file_grants_lost(username, users, settings=None):
    """Rules file grants that removing username would leave without an account (D83).

    users: every account (name -> info with roles). Returns {grant: [folders]} for user:{username}
    and for each role:{name} that no built-in role or other account holds.
    """
    lost_roles = lost_role_grants(username, users)
    found = {}
    for folder, grant in _grant_folders(settings):
        if grant == f"user:{username}" or grant in lost_roles:
            found.setdefault(grant, set()).add("/".join(folder))
    return {grant: sorted(folders) for grant, folders in sorted(found.items())}


def has_add_grant(username):
    if is_admin(username):
        return False
    return any(username in rule.get("add", ()) for rule in _rules.values())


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
             "employee_folder": _users[name]["employee_folder"], "full_name": _users[name]["full_name"]}
            for name in sorted(_users)]


@locked
def invalidate_rules():
    global _rules, _grant_rules, _users, _yaml_grants, _catalog_rows, _created_by
    _rules = {}
    _grant_rules = {}
    _users = {}
    _yaml_grants = {}
    _catalog_rows = ()
    _created_by = {}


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


def may_change(username, file, override=None):
    """Replace, delete or move a file: add rights on its folder and read rights on the file (D20)."""
    folder = _parts(file)[:-1]
    return bool(folder) and may_add(username, "/".join(folder)) and may_read(username, file, override)


def may_move(username, source, destination):
    if is_admin(username):
        return False
    rules = _rules
    return all(
        _allowed(rules, username, folder, "add") for folder in (source, destination)
    )
