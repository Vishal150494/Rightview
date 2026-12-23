from concurrent.futures import ThreadPoolExecutor

import pytest

from rightview import access, accounts, index, pipeline, search, store
from rightview.embeddings import FakeEmbedder
from rightview.lock import shared_lock
from scripts import setup_demo
from test_search import VISIBLE


PERSONAL = {**VISIBLE, "meera": {1, 2, 3, 6, 9, 10, 11, 12}}


@pytest.mark.parametrize("question", [
    "What was my net pay?", "MY leave", "How many days do I get", "Tell me",
    "Is this mine?", "for myself", "I'm new", "I’m new",
])
def test_personal_words(question):
    assert search.is_personal(question)


@pytest.mark.parametrize("question", [
    "myth", "Mysore office", "item list", "image", "media", "Rohan Mehta",
    "Imran", "IMEI number", "",
])
def test_other_words(question):
    assert not search.is_personal(question)


@pytest.mark.parametrize("path,owner", [
    ("HR/Payslips/Rohan/05.pdf", "Rohan"),
    ("HR/Payslips/Rohan/2026/x.pdf", "Rohan"),
    ("HR/Payslips/x.pdf", None), ("HR/Reviews/06.pdf", None),
    ("Policies/01.pdf", None), ("HR/Payslips/../Finance/x.pdf", None),
])
def test_personal_owner(path, owner):
    assert access.personal_owner(path) == owner


def test_names():
    users = {name: {"employee_folder": name} for name in ("Rohan", "Ananya")}
    users["admin"] = {"employee_folder": None}
    assert search.named_employees("show me Ananya's pay", users) == {"Ananya"}
    assert search.named_employees("ANANYA’s slip", users) == {"Ananya"}
    assert search.named_employees("compare Rohan and Ananya", users) == {"Rohan", "Ananya"}
    assert not search.named_employees("Ananyas", users)
    assert not search.named_employees("my pay", users)
    for folder in ("Ananya_Rao", "Ananya-Rao"):
        assert search.named_employees("ananya rao", {"a": {"employee_folder": folder}}) == {folder}


@pytest.fixture
def loaded(credentials):
    embedder = FakeEmbedder()
    # setup() rather than main(): main() turns any error into argparse's SystemExit, and a
    # SystemExit raised in a fixture leaves pytest's fixture state broken, so every later test on
    # the same xdist worker errors at setup (the Dec 22 cascade of 21 errors).
    setup_demo.setup(embedder)
    return embedder


def test_scope_for_each_user(loaded):
    for personal, expected in [(True, PERSONAL), (False, VISIBLE)]:
        for user, numbers in expected.items():
            hits = search.search(user, "the", loaded, limit=100, personal=personal)
            assert {int(hit["name"][:2]) for hit in hits} == numbers


def test_pay_questions(loaded):
    own = "What was my net pay in October?"
    show = "Can you show me Ananya Rao's net pay?"
    compare = "Compare my net pay with Ananya's"
    for user, question, personal, payslips in [
        ("meera", own, True, set()), ("rohan", own, True, {5}),
        ("meera", "What is Ananya Rao's net pay for October?", False, {4, 5}),
        ("meera", show, True, {4}), ("rohan", show, True, {5}),
        ("meera", compare, True, {4}), ("rohan", compare, True, {5}),
        ("admin", "Show me Rohan's payslip", True, set()),
    ]:
        assert search.is_personal(question) is personal
        named = search.named_employees(question, accounts.all_users())
        hits = search.search(user, question, loaded, limit=100, personal=personal, named=named)
        assert {int(hit["name"][:2]) for hit in hits} & {4, 5} == payslips
        text = " ".join(hit["text"] for hit in hits)
        assert ("1,47,382" in text) == (4 in payslips)
        assert ("58,916" in text) == (5 in payslips)


def test_recheck_excludes_file_moved_to_unnamed_folder(loaded, monkeypatch):
    original = index.search
    numbers = {row["id"]: int(row["name"][:2]) for row in store.ready_files()}

    def move_after_retrieval(vector, allowed_ids, limit):
        assert {numbers[file_id] for file_id in allowed_ids} == PERSONAL["meera"]
        hits = original(vector, allowed_ids, limit)
        pipeline.move("meera", hits[0]["file_id"], "HR/Payslips/Rohan", loaded)
        return hits

    monkeypatch.setattr(index, "search", move_after_retrieval)
    assert search.search("meera", "leave", loaded, limit=1, personal=True) == []


def test_embedding_outside_lock(loaded, monkeypatch):
    original = loaded.embed_query

    def try_lock():
        if not shared_lock.acquire(blocking=False):
            return False
        shared_lock.release()
        return True

    def embed(query):
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(try_lock).result(timeout=2)
        return original(query)

    monkeypatch.setattr(loaded, "embed_query", embed)
    assert search.search("rohan", "my pay", loaded, personal=True)
