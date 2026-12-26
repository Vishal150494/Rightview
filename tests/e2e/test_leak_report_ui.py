"""Leak report sections (D86) and the access map on the empty chat and the Access page (D87)."""
import base64
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import make_pdf, no_sideways_scroll, unique


def upload(page, folder, name, lines):
    """Upload one PDF as the signed-in user through the API, from inside the page (same cookie, CSRF)."""
    status = page.evaluate(
        """async ([folder, name, data]) => {
            const me = await (await fetch('/api/me')).json();
            const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0));
            const form = new FormData();
            form.append('folder', folder);
            form.append('confirm_everyone', 'false');
            form.append('file', new File([bytes], name, {type: 'application/pdf'}));
            const r = await fetch('/api/files', {method: 'POST', headers: {'X-CSRF-Token': me.csrf_token}, body: form});
            return r.status;
        }""",
        [folder, name, base64.b64encode(make_pdf(lines)).decode("ascii")],
    )
    assert status == 201


@pytest.mark.parametrize("theme,width,height", [("light", 1280, 900), ("dark", 360, 740)])
def test_leak_report_has_demo_and_access_sections(login, theme, width, height):
    # A file meera may read, worded like questions 12 and 13: it must not count as a leak.
    meera = login("meera")
    upload(meera, "HR", unique("Deccan_Steel_Net_Pay_Notes") + ".pdf",
           ["What price per tonne do we pay Deccan Steel?", "What was my net pay in October?"])
    admin = login("admin")
    if theme == "dark":
        admin.get_by_role("button", name="Switch to dark theme").click()
        expect(admin.locator("html")).to_have_class(re.compile(r"\bdark\b"))
    admin.set_viewport_size({"width": width, "height": height})
    admin.goto("/admin/leaks")
    demo = admin.get_by_role("region", name="Demo leak check (26 questions)")
    access = admin.get_by_role("region", name="Access self-test")
    expect(demo).to_be_visible()
    expect(demo.get_by_text("Asks the 26 fixed questions as the demo users")).to_be_visible()
    expect(access.get_by_text("Searches as every user for every file")).to_be_visible()
    demo.get_by_role("button", name="Run quick check").click()
    expect(demo.get_by_text("26 of 26 passed")).to_be_visible(timeout=30000)
    access.get_by_role("button", name="Run access self-test").click()
    expect(access.get_by_text("Pass", exact=True)).to_be_visible(timeout=60000)
    expect(access.get_by_text(re.compile(r"^\d+ users, \d+ files, \d+ searches · 0 failures$"))).to_be_visible()
    assert no_sideways_scroll(admin)


def label_px(chart):
    """The on-screen size of the map's labels: font units scaled by the drawn width over the view box."""
    expect(chart.locator("text[data-label]").first).to_be_visible()
    return chart.evaluate("""e => {
        const scale = e.getBoundingClientRect().width / e.viewBox.baseVal.width
        return Math.min(...[...e.querySelectorAll('text[data-label]')].map(t => Number(t.getAttribute('font-size')) * scale))
    }""")


def lit_names(page):
    return [folder["folder"] for folder in page.evaluate("async () => (await (await fetch('/api/me/access-map')).json()).lit")]


@pytest.mark.parametrize("theme,width,height", [("light", 1280, 900), ("dark", 1280, 900), ("light", 360, 740)])
def test_empty_chat_map_shows_only_readable_folders(login, theme, width, height):
    rohan = login("rohan")
    if theme == "dark":
        rohan.get_by_role("button", name="Switch to dark theme").click()
    rohan.set_viewport_size({"width": width, "height": height})
    names = lit_names(rohan)
    assert "HR" in names and "Policies" in names
    assert not {"Finance", "Archive"} & set(names)
    label = "Folders with files you can read: " + ", ".join(names)
    chart = rohan.get_by_role("img", name=label)
    expect(chart).to_be_visible()
    labels = chart.locator("text[data-label]").all_text_contents()
    assert len(labels) == min(len(names), 8)
    assert all(label == name or label.endswith("…") and name.startswith(label[:-1])
               for label, name in zip(labels, names))
    assert chart.locator('[data-block="locked"]').count() == 4
    assert chart.locator('[data-block="locked"] text').count() == 0
    hidden = rohan.locator("figcaption li").all_text_contents()
    assert [item.split(":")[0] for item in hidden] == names
    for word in ("Finance", "Archive", "Reviews", "Compensation"):
        assert word not in chart.evaluate("e => e.outerHTML")
    fill = chart.locator('[data-block="lit"] polygon').last.evaluate("e => getComputedStyle(e).fill")
    assert fill == ("rgb(92, 200, 188)" if theme == "dark" else "rgb(11, 110, 110)")
    assert label_px(chart) >= 11
    box = chart.evaluate("e => e.getBoundingClientRect().right")
    assert box <= width
    assert no_sideways_scroll(rohan)


@pytest.mark.parametrize("width,height", [(1280, 900), (360, 740)])
def test_admin_access_page_map_names_every_top_level_folder(login, width, height):
    admin = login("admin", width, height)
    admin.goto("/admin")
    chart = admin.get_by_role("img", name=re.compile(r"^Top-level folders: "))
    expect(chart).to_be_visible()
    label = chart.get_attribute("aria-label")
    for name in ("Archive", "Finance", "HR", "Policies"):
        assert name in label
    assert chart.locator('[data-block="locked"]').count() == 4
    assert label_px(chart) >= 11
    assert no_sideways_scroll(admin)
