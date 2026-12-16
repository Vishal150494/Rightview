import re

from fastapi.testclient import TestClient

from rightview import pipeline, store
from rightview.embeddings import EmbeddingError
from rightview.models import FakeModel
from rightview.server import create_app
from test_access import SETTINGS
from test_my import loaded
from test_search_api import sign_in


PATH = "/api/admin/status"


def test_status_permissions_and_clean_counts(loaded):
    with TestClient(create_app(loaded, SETTINGS, FakeModel(None))) as client:
        assert client.get(PATH).status_code == 401
        bodies = set()
        for user in ("rohan", "meera", "finance_user"):
            sign_in(client, user)
            response = client.get(PATH)
            assert response.status_code == 403
            bodies.add(response.content)
        assert len(bodies) == 1
        sign_in(client, "admin")
        schema = client.get("/openapi.json").json()
        response = schema["paths"][PATH]["get"]["responses"]["200"]
        assert response["content"]["application/json"]["schema"]
        result = client.get(PATH).json()
        counts = client.app.state.reconcile_report["counts"]
        assert counts["embedding_errors"] == 0 and not any(counts.values())
        assert result == {
            "startup": counts,
            "files": dict(ready=17, pending=0, unreadable=0, missing=0, changed=0),
            "problems": [],
            "rules_valid": True,
            "rules_error": None,
        }


def test_repairs_and_live_problems(loaded, monkeypatch):
    app = create_app(loaded, SETTINGS, FakeModel(None))
    with TestClient(app):
        missing, changed, pending = store.all_files()[:3]
    files = store.data_dir() / "files"
    (files / missing["storage_name"]).unlink()
    (files / changed["storage_name"]).write_bytes(b"changed")
    store.reset_pending(pending["id"])

    def fail(texts):
        raise EmbeddingError("private embedding error")

    monkeypatch.setattr(loaded, "embed_documents", fail)
    with TestClient(app) as client:
        sign_in(client, "admin")
        before = client.get(PATH).json()
        assert before["startup"]["embedding_errors"] == 1
        assert before["startup"]["marked_missing"] == before["startup"]["marked_changed"] == 1
        unreadable = pipeline.add("meera", "Policies", "broken.pdf", b"invalid", loaded)
        assert store.file_record(unreadable)["status"] == "unreadable"
        with store._catalog() as (db, _):
            db.execute("UPDATE files SET error = ? WHERE id = ?", ("private catalog detail", unreadable))
        response = client.get(PATH)
        result = response.json()
        assert result["startup"] == before["startup"]
        assert result["files"] == dict(ready=14, pending=1, unreadable=1, missing=1, changed=1)
        assert result["problems"] == [
            dict(file_id=row["id"], folder=row["folder"], name=row["name"], status=status)
            for row, status in [(missing, "missing"), (changed, "changed"), (pending, "pending"),
                                (store.file_record(unreadable), "unreadable")]
        ]
        assert not re.search(r"[0-9a-f]{32}", response.text, re.I)
        for forbidden in ("FICTIONAL TEST DOCUMENT", "private catalog detail", "private embedding error"):
            assert forbidden not in response.text
