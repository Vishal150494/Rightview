import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from threading import Event

import pytest
from anyio import to_thread
from fastapi.testclient import TestClient

from rightview import access, accounts, answers, pipeline, search, server, store
from rightview.models import ModelError
from rightview.server import create_app
from test_access import SETTINGS
from test_ask_stream import ANSWER, QUESTION, REFUSAL, REPLY, disconnect, events, model, post
from test_documents import text_pdf
from test_my import loaded
from test_question_audit import rows
from test_search_api import sign_in
from test_user_management import NEW, account_audit, add, password, sign_in_as


HISTORY = "/api/history"


@pytest.fixture
def rules(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_bytes(SETTINGS.read_bytes())
    return path


@pytest.fixture
def client(loaded, model, rules):
    with TestClient(create_app(loaded, rules, model)) as client:
        yield client


def page(client, **params):
    response = client.get(HISTORY, params=params)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def saved(client):
    entry, = page(client)["entries"]
    return entry


def ask(client, question=QUESTION):
    response = post(client, question)
    return int(response.headers["x-history-id"]), events(response)[-1][1]


def test_private_history_survives_logout(client):
    assert client.get(HISTORY).status_code == 401
    sign_in(client, "rohan")
    entry_id, result = ask(client)
    row, = rows()
    assert entry_id == row["id"]
    expected = {"id": entry_id, "asked_at": row["occurred_at"], "question": QUESTION,
                "status": "answered", **result}
    assert client.post("/api/logout").status_code == 200
    assert client.get(HISTORY).status_code == 401
    sign_in(client, "rohan")
    assert saved(client) == expected

    other = TestClient(client.app)
    sign_in(other, "meera")
    assert page(other) == {"username": "meera", "entries": [], "has_more": False}
    foreign = other.delete(f"{HISTORY}/{entry_id}")
    missing = other.delete(f"{HISTORY}/{entry_id + 1}")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert foreign.headers["cache-control"] == "no-store"
    assert other.delete(HISTORY).status_code == 200
    sign_in(other, "admin")
    for response in (other.get(HISTORY), other.delete(HISTORY), other.delete(f"{HISTORY}/{entry_id}")):
        assert response.status_code == 403
        assert response.headers["cache-control"] == "no-store"
    assert ANSWER not in other.get("/api/admin/audit").text
    assert saved(client) == expected


@pytest.mark.parametrize("path", ["/api/ask", "/api/ask/stream"])
@pytest.mark.parametrize("replace_at", ["before retrieval", "before model", "before final", None])
def test_question_stays_with_the_original_account(client, loaded, model, monkeypatch, path, replace_at):
    admin = TestClient(client.app)
    sign_in(admin, "admin")
    secret = password()
    assert add(admin, secret=secret).status_code == 201
    sign_in_as(client, NEW, secret)
    private_text = "Private payslip fixture for the replacement account"
    pipeline.add("meera", "HR/Payslips/Rohan", "Private fixture.pdf", text_pdf([private_text]), loaded)
    question = "Private payslip fixture"

    def replace_account():
        assert admin.delete(f"/api/admin/users/{NEW}").status_code == 200
        assert add(admin, secret=secret, roles=["Employee", "HR"]).status_code == 201

    if replace_at == "before retrieval":
        embed_query = loaded.embed_query

        def replace_during_embedding(text):
            replace_account()
            return embed_query(text)

        monkeypatch.setattr(loaded, "embed_query", replace_during_embedding)
    elif replace_at == "before model":
        prepare = answers._prepare

        def replace_after_retrieval(*args, **kwargs):
            prepared = prepare(*args, **kwargs)
            assert prepared[0]
            replace_account()
            return prepared

        monkeypatch.setattr(answers, "_prepare", replace_after_retrieval)
    elif replace_at == "before final":
        if path.endswith("/stream"):
            original = model.stream

            async def replace_after_stream(messages):
                async with aclosing(original(messages)) as fragments:
                    async for fragment in fragments:
                        yield fragment
                await to_thread.run_sync(replace_account)

            model.stream = replace_after_stream
        else:
            def replace_during_reply(messages):
                replace_account()
                return REPLY

            model.reply = replace_during_reply

    response = client.post(path, json={"question": question})
    assert response.status_code == 200
    frames = events(response) if path.endswith("/stream") else []
    result = frames[-1][1] if frames else response.json()
    if replace_at is None:
        assert result["answer"] == ANSWER and not result["refused"]
        assert len(model.calls) == 1
        return

    assert private_text not in response.text
    assert all(private_text not in message["content"] for call in model.calls for message in call)
    assert len(model.calls) == (1 if replace_at == "before final" else 0)
    assert result == REFUSAL
    if replace_at != "before final" and frames:
        assert frames == [("final", REFUSAL)]
    assert client.get(HISTORY).status_code == 401
    sign_in_as(client, NEW, secret)
    assert page(client)["entries"] == []


def test_history_survives_restart(loaded, model, rules):
    with TestClient(create_app(loaded, rules, model)) as client:
        sign_in(client, "rohan")
        ask(client)
        expected = saved(client)
        unfinished_id = store.begin_question("rohan", "Unfinished question", False, save_history=True)
    with TestClient(create_app(loaded, rules, model)) as client:
        sign_in(client, "rohan")
        unfinished, answered = page(client)["entries"]
        assert answered == expected
        assert unfinished == {"id": unfinished_id, "asked_at": rows()[-1]["occurred_at"],
                              "question": "Unfinished question", "status": "stopped",
                              "answer": None, "refused": False, "sources": []}
        assert rows()[-1]["outcome"] == "stopped"


@pytest.mark.parametrize("account_store", ["readable", "empty", "unreadable"])
def test_startup_cleans_orphan_history_only_with_a_valid_account_list(loaded, model, rules, monkeypatch, account_store):
    accounts.create_user(NEW, password(), ["Employee"], None)
    orphan = store.begin_question(NEW, QUESTION, False, save_history=True)
    kept = store.begin_question("rohan", QUESTION, False, save_history=True)
    accounts.remove_user(NEW, "admin")
    assert [row["id"] for row in store.read_history(NEW, None)[0]] == [orphan]

    app = create_app(loaded, rules, model)
    if account_store == "readable":
        with TestClient(app):
            assert store.read_history(NEW, None)[0] == []
    else:
        def unavailable():
            if account_store == "unreadable":
                raise accounts.AccountsError("Accounts database could not be opened")
            return {}

        monkeypatch.setattr(accounts, "all_users", unavailable)
        with pytest.raises((access.SettingsError, accounts.AccountsError)):
            with TestClient(app):
                pytest.fail("Startup must refuse to run without a readable, nonempty account list")
        assert [row["id"] for row in store.read_history(NEW, None)[0]] == [orphan]
    assert [row["id"] for row in store.read_history("rohan", None)[0]] == [kept]


def test_rechecks_uncited_files_and_uses_current_source_names(client, loaded, rules, monkeypatch):
    hits, catalog = search.retrieve("rohan", QUESTION, loaded.embed_query(QUESTION), 100, True, None)
    cited = next(hit for hit in hits if hit["folder"] == "Policies")
    uncited = next(hit for hit in hits if hit["folder"].endswith("/Rohan"))
    monkeypatch.setattr(search, "retrieve", lambda *args: ([cited, uncited], catalog))
    sign_in(client, "rohan")
    entry_id, result = ask(client)
    assert [source["file_id"] for source in result["sources"]] == [cited["file_id"]]
    with store._catalog() as (db, _):
        entry = db.execute("SELECT sent_files, sources FROM history WHERE id = ?", (entry_id,)).fetchone()
        assert json.loads(entry["sent_files"]) == [
            {"file_id": hit["file_id"], "fingerprint": catalog[hit["file_id"]]["fingerprint"]}
            for hit in (cited, uncited)
        ]
        assert json.loads(entry["sources"]) == [{"file_id": cited["file_id"], "page": cited["page"]}]
    expected = saved(client)
    hidden = {**expected, "status": "hidden", "answer": None, "refused": False, "sources": []}
    admin = TestClient(client.app)
    sign_in(admin, "admin")
    original = rules.read_text(encoding="utf-8")
    for invalid_or_restricted in (
        original.replace("role:HR, user:rohan", "role:HR"),
        "[invalid rules",
    ):
        rules.write_text(invalid_or_restricted, encoding="utf-8")
        admin.post("/api/admin/rules/reload")
        assert saved(client) == hidden
        rules.write_text(original, encoding="utf-8")
        assert admin.post("/api/admin/rules/reload").json()["ok"]
        assert saved(client) == expected

    file_id = uncited["file_id"]
    store.set_override("admin", file_id, ["role:HR"])
    assert saved(client) == hidden
    store.remove_override("admin", file_id)
    assert saved(client) == expected
    pipeline.move("meera", file_id, "HR/Reviews", loaded)
    assert saved(client) == hidden
    pipeline.move("meera", file_id, uncited["folder"], loaded)
    assert saved(client) == expected
    pipeline.move("meera", cited["file_id"], "Policies/Archive", loaded)
    assert saved(client)["sources"] == [{**result["sources"][0], "folder": "Policies/Archive"}]


@pytest.mark.parametrize("change", ["replace", "delete"])
def test_file_changes_hide_the_entire_answer(client, loaded, change):
    sign_in(client, "rohan")
    _, result = ask(client)
    source, = result["sources"]
    if change == "replace":
        pipeline.replace("meera", source["file_id"], text_pdf(["New document text"]), loaded)
    else:
        pipeline.delete("meera", source["file_id"])
    response = client.get(HISTORY)
    assert source["name"] not in response.text
    entry, = response.json()["entries"]
    assert (entry["status"], entry["answer"], entry["sources"]) == ("hidden", None, [])


def test_delete_clear_and_audit_are_independent(client, model):
    sign_in(client, "rohan")
    first, _ = ask(client, "Leave policy?")
    second, _ = ask(client)
    assert not any("Leave policy?" in message["content"] for message in model.calls[-1])
    assert client.delete(f"{HISTORY}/{first}", headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.delete(HISTORY, headers={"X-CSRF-Token": ""}).status_code == 403
    response = client.delete(f"{HISTORY}/{first}")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert [row["id"] for row in rows()] == [first, second]
    assert saved(client)["id"] == second
    store.clear_audit("admin", second)
    assert rows() == []
    assert saved(client)["id"] == second
    third, _ = ask(client, "Travel policy?")
    response = client.delete(HISTORY)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert page(client) == {"username": "rohan", "entries": [], "has_more": False}
    assert [row["id"] for row in rows()] == [third]


@pytest.mark.parametrize("clearer", ["rohan", "meera"])
def test_clear_history_only_skips_earlier_requests_from_the_same_user(client, monkeypatch, clearer):
    sign_in(client, "rohan")
    clearing = TestClient(client.app)
    sign_in(clearing, clearer)
    arrived, release = Event(), Event()
    current_user = server.current_user

    def pause(request):
        if request.url.path == "/api/ask/stream" and not arrived.is_set():
            arrived.set()
            assert release.wait(30)
        return current_user(request)

    monkeypatch.setattr(server, "current_user", pause)
    with ThreadPoolExecutor() as pool:
        stream = pool.submit(post, client)
        try:
            assert arrived.wait(30)
            assert rows() == []
            assert clearing.delete(HISTORY).status_code == 200
        finally:
            release.set()
        assert events(stream.result(timeout=30))[-1][0] == "final"

    row, = rows()
    assert (row["username"], row["question"], row["outcome"]) == ("rohan", QUESTION, "answered")
    assert [entry["id"] for entry in page(client)["entries"]] == ([] if clearer == "rohan" else [row["id"]])
    later, _ = ask(client, "Leave policy?")
    assert page(client)["entries"][0]["id"] == later


@pytest.mark.parametrize("clear_all", [False, True])
def test_deleting_a_running_entry_never_recreates_it(client, model, clear_all):
    sign_in(client, "rohan")
    started, release = Event(), Event()

    async def pause():
        started.set()
        assert await to_thread.run_sync(release.wait, 30)

    model.before_fragment = pause
    with ThreadPoolExecutor() as pool:
        stream = pool.submit(post, client)
        try:
            assert started.wait(30)
            entry = saved(client)
            assert entry["status"] == "running" and entry["answer"] is None
            path = HISTORY if clear_all else f"{HISTORY}/{entry['id']}"
            assert client.delete(path).status_code == 200
        finally:
            release.set()
        assert events(stream.result(timeout=30))[-1][0] == "final"
    assert page(client)["entries"] == []
    row, = rows()
    assert row["outcome"] == "answered"


@pytest.mark.parametrize("status", ["failed", "stopped"])
def test_unanswered_entries_keep_only_the_question(client, model, status):
    sign_in(client, "rohan")
    if status == "failed":
        model.raise_after = (16, ModelError("private model error"))
        frames = events(post(client))
        assert frames[0][0] == "delta" and frames[-1][0] == "error"
    else:
        assert any(frame.startswith(b"event: delta") for frame in asyncio.run(disconnect(client, model, "delta")))
    entry = saved(client)
    assert entry["question"] == QUESTION
    assert entry["status"] == status
    assert (entry["answer"], entry["sources"], entry["refused"]) == (None, [], False)


def test_refusal_and_revocation_look_the_same_in_history(client, model):
    sign_in(client, "rohan")
    model.reply = lambda _: {"answer": "Unsupported", "sources": [99]}
    _, result = ask(client)
    assert result == REFUSAL
    first = saved(client)
    model.reply = lambda _: REPLY

    async def revoke():
        model.before_fragment = None
        for hit in store.ready_files():
            if hit["folder"] == "Policies" or hit["folder"].endswith("/Rohan"):
                store.set_override("admin", hit["id"], [])

    model.before_fragment = revoke
    _, result = ask(client)
    assert result == REFUSAL
    second = page(client)["entries"][0]
    assert {k: v for k, v in first.items() if k not in ("id", "asked_at")} == {
        k: v for k, v in second.items() if k not in ("id", "asked_at")
    }
    assert [row["outcome"] for row in rows()] == ["refused", "revoked"]


@pytest.mark.parametrize("interrupted", [False, True])
def test_reused_username_starts_empty(client, monkeypatch, interrupted):
    sign_in(client, "admin")
    secret = password()
    assert add(client, secret=secret).status_code == 201
    other = TestClient(client.app)
    sign_in_as(other, NEW, secret)
    ask(other)
    assert saved(other)["question"] == QUESTION
    if interrupted:
        remove = accounts.remove_user

        def interrupt(username, admin):
            remove(username, admin)
            raise RuntimeError("interrupted")

        monkeypatch.setattr(accounts, "remove_user", interrupt)
    response = client.delete(f"/api/admin/users/{NEW}")
    assert response.status_code == (500 if interrupted else 200)
    assert other.get(HISTORY).status_code == 401
    assert add(client, secret=secret).status_code == 201
    sign_in_as(other, NEW, secret)
    assert page(other)["entries"] == []
    assert [action for _, action, _ in account_audit()] == (
        ["user_add", "user_add"] if interrupted else ["user_add", "user_remove", "user_add"])


def test_only_streams_save_history(client):
    sign_in(client, "rohan")
    for path in ("/api/ask", "/api/search"):
        assert client.post(path, json={"question": QUESTION}).status_code == 200
    sign_in(client, "admin")
    assert client.post("/api/admin/leak-check").json()["status"] == "done"
    sign_in(client, "rohan")
    assert page(client)["entries"] == []


def test_history_pagination(client):
    sign_in(client, "rohan")
    ids = [store.begin_question("rohan", f"Question {i}", False, save_history=True) for i in range(52)]
    first = page(client)
    assert first["has_more"] and [entry["id"] for entry in first["entries"]] == ids[:1:-1]
    second = page(client, before=first["entries"][-1]["id"])
    assert not second["has_more"] and [entry["id"] for entry in second["entries"]] == ids[1::-1]
