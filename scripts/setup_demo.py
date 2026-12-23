import argparse
import os
from collections import Counter
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path

from rightview import access, accounts, index, pipeline, store
from rightview.embeddings import FakeEmbedder, OllamaEmbedder
from rightview.instance import InstanceBusy, instance_lock
from rightview.lock import shared_lock
from rightview.reconcile import reconcile
from rightview.settings import load_settings


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo"
ARCHIVE_FILE = Path("Archive/17_Bonus_Register_2025.pdf")
DEMO_USERS = (
    ("admin", ["Admin"], None, None),
    ("rohan", ["Employee"], "Rohan", "Rohan Mehta"),
    ("ananya", ["Employee"], "Ananya", "Ananya Rao"),
    ("meera", ["HR"], None, "Meera Iyer"),
    ("finance_user", ["Finance"], None, None),
)
OWNERS = {"Policies": "meera", "HR": "meera", "Finance": "finance_user", "Archive": "meera"}


def setup(embedder):
    with instance_lock(store.data_dir()):
        _load_demo(embedder)


@contextmanager
def _archive_add_rule(settings, users, *, read=False):
    # The instance lock keeps the server offline while simulating a removed folder rule.
    with shared_lock:
        access.load_rules(settings, users)
        try:
            folder = ("Archive",)
            grants = ["role:HR"]
            members = access._members(grants, folder, users)
            access._rules[folder] = {"add": members}
            access._grant_rules[folder] = {"add": grants}
            if read:
                # Replacing a file needs read as well as add rights on it (D20).
                access._rules[folder]["read"] = set(members)
                access._grant_rules[folder]["read"] = grants
            yield
        finally:
            access.load_rules(settings, users)


def _load_demo(embedder):
    password = os.environ.get("RIGHTVIEW_DEMO_PASSWORD")
    if not password or not 8 <= len(password.encode("utf-8")) <= 72:
        raise access.SettingsError("RIGHTVIEW_DEMO_PASSWORD must be set to 8 to 72 UTF-8 bytes")
    store.ensure_catalog()
    index.check_dimension(embedder.dimension)
    for name, roles, folder, full_name in DEMO_USERS:
        profile = {"roles": roles, "employee_folder": folder, "full_name": full_name}
        if accounts.get_user(name) == profile and accounts.check_password(name, password):
            continue
        accounts.create_user(name, password, roles, folder, full_name=full_name, update=True)
    settings = ROOT / "config" / "folder_rules.yaml"
    users = accounts.all_users()
    access.load_rules(settings, users)
    reconcile(embedder)
    existing = {(row["folder"], row["name"]): row for row in store.all_files()}
    overrides = {row["file_id"]: row["override"] for row in store.access_files()}
    loaded = skipped = replaced = 0
    archive = DEMO / ARCHIVE_FILE
    paths = (path for path in DEMO.rglob("*") if path.is_file() and path.suffix.lower() == ".pdf")
    for path in sorted(paths, key=lambda path: (path == archive, path)):
        relative = path.relative_to(DEMO)
        owner = OWNERS[relative.parts[0]]
        folder = relative.parent.as_posix()
        data = path.read_bytes()
        row = existing.get((folder, path.name))
        if row is not None and row["fingerprint"] == sha256(data).hexdigest():
            skipped += 1
            continue
        override = None if row is None else overrides[row["id"]]
        # Replacing needs read rights on the file (D20), which an admin's override can take away.
        if override is not None and not access.may_read(owner, f"{folder}/{path.name}", override):
            print(f"Skipped changed file {folder}/{path.name}: an admin override hides it from {owner}. "
                  "To update it, sign in as admin, open the file on the Access page, untick every box, "
                  "choose 'Use folder rule instead', then run python -m scripts.setup_demo again.")
            skipped += 1
            continue
        with _archive_add_rule(settings, users, read=row is not None) if path == archive else nullcontext():
            if row is None:
                pipeline.add(owner, folder, path.name, data, embedder)
                loaded += 1
            else:
                pipeline.replace(owner, row["id"], data, embedder)
                replaced += 1

    if loaded or replaced:
        index.compact()

    print(f"Loaded {loaded}, skipped {skipped}, replaced {replaced}")
    counts = Counter(row["status"] for row in store.all_files())
    statuses = ("ready", "pending", "unreadable", "missing", "changed")
    print(", ".join(f"{status} {counts[status]}" for status in statuses))
    print("Visible ready files")
    ready = store.ready_files()
    for username, _, _, _ in DEMO_USERS:
        visible = sum(access.may_read(username, f"{r['folder']}/{r['name']}", r["override"])
                      for r in ready)
        print(username, visible)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Load the Rightview demo PDFs.")
    parser.add_argument("--embedder", choices=("ollama", "fake"))
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        choice = args.embedder or settings.embedder
        setup(OllamaEmbedder() if choice == "ollama" else FakeEmbedder())
    except (InstanceBusy, access.SettingsError) as error:
        parser.error(str(error))
    except index.DimensionMismatch:
        parser.error(
            "The index uses a different embedding size. For demo data only, "
            f"delete the data folder ({store.data_dir().resolve()}) and run again. "
            "For a real store, rebuild the index by re-indexing the documents. "
            "Do not delete the data folder."
        )


if __name__ == "__main__":
    main()
