"""Sprint 8c shell: the desktop rail stays pinned while the page scrolls."""
import json

import pytest
from playwright.sync_api import expect


def in_view(page, locator):
    box = locator.bounding_box()
    height = page.viewport_size["height"]
    return box is not None and box["y"] >= 0 and box["y"] + box["height"] <= height


def test_rail_stays_pinned_while_the_page_scrolls(login):
    admin = login("admin", 1280, 600)
    admin.goto("/admin/audit")
    expect(admin.get_by_role("heading", name="Audit log")).to_be_visible()
    admin.mouse.wheel(0, 5000)
    admin.wait_for_timeout(300)
    assert admin.evaluate("window.scrollY") > 0
    assert in_view(admin, admin.get_by_role("button", name="Log out"))
    assert in_view(admin, admin.get_by_text("Server status:"))
    collapse = admin.get_by_role("button", name="Collapse sidebar")
    expect(collapse).to_have_attribute("title", "Collapse sidebar")


@pytest.mark.parametrize("width,height", [(1280, 800), (360, 740)])
def test_chat_follows_the_latest_answer_above_the_composer(login, width, height):
    page = login("rohan", width, height)
    source = {"file_id": 1, "folder": "Policies", "name": "Leave Policy.pdf", "page": 2}
    result = {"answer": "The leave policy gives employees 20 days of earned leave each year.",
              "refused": False, "sources": [source]}

    def entry(number):
        return {"id": number, "question": f"Saved question {number}", "status": "answered",
                "asked_at": "2026-12-25T00:00:00Z", **result}

    def history(route):
        if "before=" in route.request.url:
            route.fulfill(json={"username": "rohan", "entries": [entry(1)], "has_more": False})
        else:
            route.fulfill(json={"username": "rohan", "entries": [entry(number) for number in range(9, 1, -1)],
                                "has_more": True})

    page.route("**/api/history*", history)
    page.reload()
    newest = page.locator("main ol > li").last
    composer = page.locator("main [data-slot=card]").filter(has=page.get_by_label("Your question"))

    def check_latest(question):
        expect(newest.get_by_role("heading", name=question)).to_be_visible()
        expect(newest.get_by_role("heading", name="Sources")).to_be_visible()
        expect(newest.get_by_role("button", name=f"Delete question: {question}")).to_be_visible()
        turn = newest.bounding_box()
        box = composer.bounding_box()
        assert 0 <= turn["y"] < turn["y"] + turn["height"] <= box["y"] <= height

    check_latest("Saved question 9")
    question = page.get_by_label("Your question")
    send = page.get_by_role("button", name="Send")

    def stream(route):
        entry_id = "10" if route.request.post_data_json["question"] == "New question" else "11"
        route.fulfill(content_type="text/event-stream", body=f"event: final\ndata: {json.dumps(result)}\n\n",
                      headers={"X-History-Id": entry_id})

    page.route("**/api/ask/stream", stream)
    question.fill("New question")
    send.click()
    check_latest("New question")

    page.evaluate("window.scrollBy(0, -40)")
    page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    position = page.evaluate("window.scrollY")
    question.fill("Question while scrolled up")
    send.click()
    expect(newest.get_by_role("button", name="Delete question: Question while scrolled up")).to_be_visible()
    assert page.evaluate("window.scrollY") == position

    page.evaluate("window.scrollTo(0, 0)")
    page.get_by_role("button", name="Show earlier questions").click()
    expect(page.get_by_role("heading", name="Saved question 1")).to_be_visible()
    assert page.evaluate("window.scrollY") == 0
