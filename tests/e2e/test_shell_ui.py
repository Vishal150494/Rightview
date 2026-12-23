"""Sprint 8c shell: the desktop rail stays pinned while the page scrolls."""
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
