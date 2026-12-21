"""Sprint 8c admin screens."""
import csv
import io
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_audit_log_downloads_as_csv(login, theme):
    admin = login("admin")
    if theme == "dark":
        admin.get_by_role("button", name="Switch to dark theme").click()
    admin.get_by_role("link", name="Audit").click()
    admin.get_by_role("button", name="Download log").click()
    dialog = admin.get_by_role("dialog", name="Download log")
    today = datetime.now(UTC).date()
    start = str(today - timedelta(days=29))
    expect(dialog.get_by_label("From")).to_have_value(start)
    expect(dialog.get_by_label("To")).to_have_value(str(today))
    with admin.expect_download() as info:
        dialog.get_by_role("link", name="Download CSV").click()
    download = info.value
    assert download.suggested_filename == f"rightview-audit-{start}-to-{today}.csv"
    rows = list(csv.reader(io.StringIO(open(download.path(), encoding="utf-8").read())))
    assert rows[0] == ["occurred_at", "user", "action", "folder", "file", "details"]
    assert all(row[0][:10] >= start for row in rows[1:])
    dialog.get_by_role("button", name="Close").click()
    admin.get_by_label("Action").select_option("export")
    expect(admin.get_by_role("cell", name=f"{start} to {today}, {len(rows) - 1} rows").first).to_be_visible()
