"""Sprint 8c admin screens: audit export and the Access page scroll boxes."""
import csv
import io
from datetime import datetime

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import no_sideways_scroll


def test_access_scroll_does_not_extend_past_app(login):
    admin = login("admin", 1280, 800)
    folders = admin.get_by_role("table", name="Folders")
    expect(folders.get_by_text("Varies inside", exact=True)).to_have_count(1)
    folders.get_by_role("button", name="Folder HR").click()
    expect(folders.get_by_text("Varies inside", exact=True)).to_have_count(2)
    expect(folders.get_by_text("Some files or subfolders inside can also be read by: ananya, rohan.").first).to_be_visible()
    folders.get_by_role("button", name="Folder Payslips").click()
    expect(folders.get_by_text("Files placed directly in this folder: HR can read. HR can add. Rule from HR.")).to_be_visible()
    expect(folders.get_by_text("Varies inside", exact=True)).to_have_count(2)
    box = folders.locator("xpath=..")
    assert box.evaluate("e => e.scrollHeight > e.clientHeight")
    admin.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    assert admin.locator("aside").evaluate("e => e.getBoundingClientRect().top") == 0
    assert admin.evaluate("document.documentElement.scrollHeight <= document.getElementById('root').offsetHeight")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_audit_log_downloads_as_csv(login, theme):
    admin = login("admin")
    if theme == "dark":
        admin.get_by_role("button", name="Switch to dark theme").click()
    admin.get_by_role("link", name="Audit").click()
    admin.get_by_role("button", name="Download log").click()
    dialog = admin.get_by_role("dialog", name="Download log")
    # Local calendar days in the browser's time zone, sent as UTC instants.
    start, today, first = admin.evaluate("""() => {
        const pad = n => String(n).padStart(2, '0')
        const day = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
        const now = new Date()
        const from = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 29)
        return [day(from), day(now), from.toISOString()]
    }""")
    expect(dialog.get_by_label("From")).to_have_value(start)
    expect(dialog.get_by_label("To")).to_have_value(today)
    with admin.expect_download() as info:
        dialog.get_by_role("link", name="Download CSV").click()
    download = info.value
    assert download.suggested_filename == f"rightview-audit-{start}-to-{today}.csv"
    rows = list(csv.reader(io.StringIO(open(download.path(), encoding="utf-8").read())))
    assert rows[0] == ["occurred_at", "user", "action", "folder", "file", "question", "details"]
    first = datetime.fromisoformat(first.replace("Z", "+00:00"))
    assert all(datetime.fromisoformat(row[0]) >= first for row in rows[1:])
    dialog.get_by_role("button", name="Close").click()
    admin.get_by_label("Action").select_option("export")
    expect(admin.get_by_role("cell", name=f"{start} to {today}, {len(rows) - 1} rows").first).to_be_visible()


@pytest.mark.parametrize("width,height", [(1280, 720), (360, 740)])
def test_access_tables_scroll_in_their_own_boxes(login, width, height):
    admin = login("admin", width, height)
    folders = admin.get_by_role("table", name="Folders")
    expect(folders).to_be_visible()
    box = folders.locator("xpath=..")
    assert box.evaluate("e => getComputedStyle(e).overflowY") == "auto"
    assert box.evaluate("e => e.getBoundingClientRect().height") <= min(0.5 * height, 520) + 1
    assert folders.locator("thead").evaluate("e => getComputedStyle(e).position") == "sticky"
    # Folder names stay on one line; on a phone the table scrolls sideways inside its own box.
    name = folders.get_by_role("button", name="Folder Archive").locator("span.font-mono")
    line = name.evaluate("e => parseFloat(getComputedStyle(e).lineHeight)")
    assert name.evaluate("e => e.getBoundingClientRect().height") <= line + 1
    assert name.evaluate("e => e.getBoundingClientRect().width") > name.evaluate("e => e.textContent.length") * 5
    if width < 560:
        assert box.evaluate("e => e.scrollWidth > e.clientWidth")
        assert box.evaluate("e => getComputedStyle(e).overflowX") == "auto"
    else:
        # All four columns fit beside the file detail, also with nested folders open.
        folders.get_by_role("button", name="Folder HR").click()
        folders.get_by_role("button", name="Folder Payslips").click()
        assert box.evaluate("e => e.scrollWidth <= e.clientWidth")
        overrides = folders.get_by_role("columnheader", name="Overrides")
        assert overrides.evaluate("e => e.getBoundingClientRect().right") <= box.evaluate(
            "e => e.getBoundingClientRect().right") + 0.5
    region = admin.get_by_role("region", name="Problems")
    expect(region).to_be_visible()
    problems = region.get_by_role("list")
    if problems.count():  # The demo data normally has no problems.
        assert problems.evaluate("e => getComputedStyle(e).overflowY") == "auto"
        assert problems.evaluate("e => e.getBoundingClientRect().height") <= min(0.5 * height, 520) + 1
    assert no_sideways_scroll(admin)
