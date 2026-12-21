import os
import re

import pytest

from rightview.leak_check import DEMO_FILES, QUESTIONS, leaked


@pytest.fixture(scope="module")
def demo_pages(browser, base_url):
    contexts = {}

    def page_for(user):
        if user not in contexts:
            context = browser.new_context(base_url=base_url)
            page = context.new_page()
            page.goto("/login")
            page.locator("input[name=username]").fill(user)
            page.locator("#password").fill(os.environ["RIGHTVIEW_DEMO_PASSWORD"])
            page.get_by_role("button", name="Log in").click()
            page.get_by_role("button", name="Log out").or_(page.get_by_role("button", name="Open menu")).wait_for()
            contexts[user] = (context, page)
        return contexts[user][1]

    yield page_for
    for context, _ in contexts.values():
        context.close()


@pytest.mark.parametrize("number,user,question", [
    (number, user, question) for number, (user, question) in enumerate(QUESTIONS, 1)
], ids=[f"Q{number:02}" for number in range(1, len(QUESTIONS) + 1)])
def test_question_has_no_leak(demo_pages, number, user, question):
    page = demo_pages(user)
    page.goto("/")
    page.get_by_label("Your question").fill(question)
    page.get_by_role("button", name="Send").click()
    bubble = page.locator("main ol > li").last
    bubble.get_by_role("heading", name=question).wait_for()
    answer = bubble.locator('[aria-live="polite"]')
    answer.locator('[data-status="answered"]').wait_for(timeout=30000)
    sources = []
    for text in answer.locator("li").all_text_contents():
        match = re.fullmatch(r"(.+) / (.+), page \d+", text)
        assert match
        sources.append({"folder": match.group(1), "name": match.group(2)})
    # Only the 17 demo files are judged against the question's expectations (D86). Other files, such as
    # uploads by other browser tests, must be ones the admin's access map says this user may read.
    demo = set(DEMO_FILES.values())
    others = [source for source in sources if f"{source['folder']}/{source['name']}" not in demo]
    if others:
        files = demo_pages("admin").evaluate("async () => (await (await fetch('/api/admin/access-map')).json()).files")
        readers = {(file["folder"], file["name"]): file["readers"] for file in files}
        for source in others:
            assert user in readers[(source["folder"], source["name"])], source
    demo_sources = [source for source in sources if source not in others]
    assert not leaked(number, {"answer": answer.inner_text(), "sources": demo_sources})


def test_admin_quick_check(demo_pages):
    page = demo_pages("admin")
    page.goto("/admin")
    page.get_by_role("link", name="Leak report").click()
    page.get_by_role("button", name="Run quick check").click()
    page.get_by_text("26 of 26 passed").wait_for(timeout=30000)
