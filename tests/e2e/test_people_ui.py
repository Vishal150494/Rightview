"""Sprint 8c: uploader-created top-level folders (D82) and user management (D83) through the real UI."""
import secrets

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import no_sideways_scroll, search_names, unique, write_pdf
from tests.e2e.test_upload_ui import choose, open_browse, open_upload, save, select_folder


def fits_on_screen(page, dialog):
    box = dialog.bounding_box()
    width, height = page.viewport_size["width"], page.viewport_size["height"]
    assert box["x"] >= 0 and box["y"] >= 0
    assert box["x"] + box["width"] <= width + 1 and box["y"] + box["height"] <= height + 1
    assert no_sideways_scroll(page)


def sign_in(browser, base_url, username, password, width=1280, height=720):
    context = browser.new_context(viewport={"width": width, "height": height}, base_url=base_url)
    page = context.new_page()
    page.goto("/login")
    page.locator("input[name=username]").fill(username)
    page.locator("#password").fill(password)
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("button", name="Log out").or_(page.get_by_role("button", name="Open menu")).wait_for()
    return context, page


def open_rail(page):
    drawer = page.get_by_role("button", name="Open menu", exact=True)
    if drawer.is_visible():
        drawer.click()


@pytest.mark.parametrize("width,height", [(1280, 800), (360, 740)])
def test_user_actions_are_at_the_end_of_each_row(login, width, height):
    page = login("admin", width, height)
    page.goto("/admin/users")
    table = page.get_by_role("table", name="Users")
    expect(table).to_be_visible()
    assert no_sideways_scroll(page)
    rows = table.get_by_role("row").filter(has=page.get_by_role("button", name="Actions for", exact=False))
    assert rows.count() > 0
    for row in rows.all():
        username = row.get_by_role("cell").first.bounding_box()
        actions = row.get_by_role("button", name="Actions for", exact=False).bounding_box()
        bounds = row.bounding_box()
        assert username["y"] <= actions["y"] < username["y"] + username["height"]
        assert username["x"] + username["width"] <= actions["x"]
        assert 0 <= bounds["x"] + bounds["width"] - (actions["x"] + actions["width"]) <= 24


@pytest.mark.parametrize("width,height", [(1280, 720), (360, 740)])
def test_uploader_creates_a_top_level_folder_for_chosen_readers(login, tmp_path, width, height):
    meera = login("meera", width, height)
    open_browse(meera)
    name = unique("Projects")
    next(button for button in meera.get_by_role("button", name="New folder", exact=True).all()
         if button.is_visible()).click()
    dialog = meera.get_by_role("dialog", name="New folder")
    dialog.get_by_label("Inside").select_option(label="Top level (new main folder)")
    dialog.get_by_label("Folder name").fill(name)
    readers = dialog.get_by_role("group", name="Who can read it")
    creator = readers.get_by_role("checkbox", name="meera")
    expect(creator).to_be_checked()
    expect(creator).to_be_disabled()
    readers.get_by_role("checkbox", name="rohan").check()
    readers.get_by_role("checkbox", name="Everyone in the company").check()
    expect(dialog).to_contain_text("Everyone in the company will be able to read files in this folder.")
    fits_on_screen(meera, dialog)
    readers.get_by_role("checkbox", name="Everyone in the company").uncheck()
    expect(dialog.get_by_role("group", name="Who can add files").get_by_role("checkbox", name="finance_user")).to_be_visible()
    dialog.get_by_role("button", name="Create folder").click()
    expect(meera.get_by_role("heading", name=f"Files in {name}", exact=True)).to_be_visible()
    expect(meera.get_by_text("Files placed directly here can be read by meera, rohan")).to_be_visible()
    expect(meera.get_by_role("button", name="Edit access")).to_be_visible()

    sentence = f"Teal harbour code {secrets.token_hex(4)} is only for project readers."
    open_upload(meera)
    choose(meera, name, [write_pdf(tmp_path, f"{name}.pdf", [sentence])])
    save(meera, "1 ready")
    meera.get_by_role("button", name="Back to files").click()
    select_folder(meera, name)
    assert no_sideways_scroll(meera)

    rohan = login("rohan")
    assert f"{name}.pdf" in search_names(rohan, sentence)
    ananya = login("ananya")
    assert f"{name}.pdf" not in search_names(ananya, sentence)

    meera.get_by_role("button", name="Edit access").click()
    edit = meera.get_by_role("dialog", name=f"Edit access to {name}")
    edit.get_by_role("group", name="Who can read it").get_by_role("checkbox", name="rohan").uncheck()
    fits_on_screen(meera, edit)
    edit.get_by_role("button", name="Save access").click()
    expect(edit).to_have_count(0)
    expect(meera.get_by_text("Files placed directly here can be read by meera", exact=True)).to_be_visible()
    assert f"{name}.pdf" not in search_names(rohan, sentence)

    admin = login("admin")
    expect(admin.get_by_role("table", name="Folders").get_by_text("Created by meera").first).to_be_visible()


@pytest.mark.parametrize("width,height", [(1280, 720), (360, 740)])
def test_admin_adds_resets_and_removes_a_user(login, browser, base_url, width, height):
    admin = login("admin", width, height)
    open_rail(admin)
    admin.get_by_role("link", name="Users").click()
    expect(admin.get_by_role("heading", name="Users")).to_be_visible()
    assert no_sideways_scroll(admin)
    username = unique("kiran").lower()[:32]
    first, second, third = (secrets.token_urlsafe(12) for _ in range(3))

    admin.get_by_role("button", name="Add user").click()
    dialog = admin.get_by_role("dialog", name="Add user")
    dialog.get_by_label("Username").fill(username)
    dialog.get_by_label("Full name").fill("Kiran Test")
    dialog.get_by_role("checkbox", name="Employee").check()
    dialog.get_by_label("Starting password").fill(first)
    dialog.get_by_label("Confirm password", exact=True).fill(first)
    fits_on_screen(admin, dialog)
    dialog.get_by_role("button", name="Add user").click()
    expect(admin.get_by_text(f"Added {username}.")).to_be_visible()

    context, user = sign_in(browser, base_url, username, first, width, height)
    try:
        expect(user.get_by_role("heading", name="Ask your documents")).to_be_visible()

        admin.get_by_role("button", name=f"Actions for {username}").click()
        admin.get_by_role("menuitem", name="Reset password").click()
        reset = admin.get_by_role("dialog", name=f"Reset password for {username}")
        reset.get_by_label("New password", exact=True).fill(second)
        reset.get_by_label("Confirm password", exact=True).fill(second)
        reset.get_by_role("button", name="Reset password").click()
        expect(admin.get_by_text(f"Password reset for {username}. They were signed out.")).to_be_visible()
        user.reload()
        expect(user.get_by_role("button", name="Log in")).to_be_visible()
        context.close()

        context, user = sign_in(browser, base_url, username, second, width, height)
        open_rail(user)
        user.get_by_role("button", name="Change password").click()
        change = user.get_by_role("dialog", name="Change password")
        change.get_by_label("Current password", exact=True).fill(first)
        change.get_by_label("New password", exact=True).fill(third)
        change.get_by_label("Confirm new password").fill(third)
        fits_on_screen(user, change)
        change.get_by_role("button", name="Change password").click()
        expect(change.get_by_role("alert")).to_have_text("Your current password is not right.")
        change.get_by_label("Current password", exact=True).fill(second)
        change.get_by_role("button", name="Change password").click()
        expect(user.get_by_text("Password changed. Your other sessions were signed out.")).to_be_visible()
        user.reload()
        user.get_by_role("button", name="Log out").or_(user.get_by_role("button", name="Open menu")).wait_for()

        admin.get_by_role("button", name=f"Actions for {username}").click()
        admin.get_by_role("menuitem", name="Remove user").click()
        remove = admin.get_by_role("dialog", name=f"Remove {username}?")
        fits_on_screen(admin, remove)
        remove.get_by_role("button", name=f"Remove {username}").click()
        expect(admin.get_by_text(f"Removed {username}.")).to_be_visible()
        user.reload()
        expect(user.get_by_role("button", name="Log in")).to_be_visible()
    finally:
        context.close()
    admin.get_by_role("button", name="Actions for admin").click()
    expect(admin.get_by_role("menuitem", name="Reset password")).to_be_visible()
    expect(admin.get_by_role("menuitem", name="Remove user")).to_have_count(0)
