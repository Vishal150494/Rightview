"""Browser tests through the real UI (Playwright, Chromium).

They need a running Rightview server loaded with the demo data and the fake
embedder, so the normal pytest run skips this folder. GitHub Actions runs them
in the e2e job (.github/workflows/tests.yml). To run them yourself:

    python -m rightview            # with RIGHTVIEW_EMBEDDER=fake, demo data loaded
    RIGHTVIEW_E2E_URL=http://127.0.0.1:8765 python -m pytest tests/e2e -p no:xdist

RIGHTVIEW_DEMO_PASSWORD must be set (it is read from the environment, never printed).
"""
import os
from pathlib import Path

import pytest

if not os.environ.get("RIGHTVIEW_E2E_URL"):
    collect_ignore_glob = ["test_*.py"]

ARTIFACTS = Path(os.environ.get("RIGHTVIEW_E2E_ARTIFACTS", "e2e-artifacts"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    setattr(item, "rep_" + report.when, report)


@pytest.fixture(scope="session")
def base_url():
    return os.environ["RIGHTVIEW_E2E_URL"].rstrip("/")


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    args = ["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else []
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(executable_path=os.environ.get("RIGHTVIEW_E2E_CHROME") or None, args=args)
        yield chromium
        chromium.close()


@pytest.fixture
def login(browser, base_url, request):
    """login(username, width=1280, height=720) -> a page signed in as that user, in its own browser profile."""
    contexts = []

    def _login(username, width=1280, height=720):
        context = browser.new_context(viewport={"width": width, "height": height}, base_url=base_url)
        contexts.append((username, context))
        page = context.new_page()
        page.goto("/login")
        page.locator("input[name=username]").fill(username)
        page.locator("#password").fill(os.environ["RIGHTVIEW_DEMO_PASSWORD"])
        page.get_by_role("button", name="Log in").click()
        page.get_by_role("button", name="Log out").or_(page.get_by_role("button", name="Open menu")).wait_for()
        return page

    yield _login
    failed = getattr(request.node, "rep_call", None) is not None and request.node.rep_call.failed
    for username, context in contexts:
        if failed:
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            for n, page in enumerate(context.pages):
                page.screenshot(path=str(ARTIFACTS / f"{request.node.name}-{username}-{n}.png"), full_page=True)
        context.close()
