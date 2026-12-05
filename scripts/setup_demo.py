import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path

from rightview import access, index, pipeline, store
from rightview.embeddings import FakeEmbedder, OllamaEmbedder
from rightview.instance import InstanceBusy, instance_lock
from rightview.reconcile import reconcile
from rightview.settings import load_settings


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo"
USERS = {
    "admin": {"roles": ["Admin"], "employee_folder": None},
    "rohan": {"roles": ["Employee"], "employee_folder": "Rohan"},
    "ananya": {"roles": ["Employee"], "employee_folder": "Ananya"},
    "meera": {"roles": ["HR"], "employee_folder": None},
    "finance_user": {"roles": ["Finance"], "employee_folder": None},
}
OWNERS = {"Policies": "meera", "HR": "meera", "Finance": "finance_user"}


def setup(embedder):
    with instance_lock(store.data_dir()):
        _load_demo(embedder)


def _load_demo(embedder):
    access.load_rules(ROOT / "config" / "folder_rules.yaml", USERS)
    index.check_dimension(embedder.dimension)
    reconcile(embedder)
    existing = {(row["folder"], row["name"]): row for row in store.all_files()}
    loaded = skipped = replaced = 0
    for path in sorted(DEMO.rglob("*")):
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        relative = path.relative_to(DEMO)
        owner = OWNERS[relative.parts[0]]
        folder = relative.parent.as_posix()
        data = path.read_bytes()
        row = existing.get((folder, path.name))
        if row is None:
            pipeline.add(owner, folder, path.name, data, embedder)
            loaded += 1
        elif row["fingerprint"] == sha256(data).hexdigest():
            skipped += 1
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
    for username in USERS:
        visible = sum(access.may_read(username, f"{r['folder']}/{r['name']}") for r in ready)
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
