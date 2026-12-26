"""Sprint 6 upload page, driven through the real UI in Chromium.

Each test uses its own file names, so tests don't depend on each other's order.
"""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import SUMMARY, no_sideways_scroll, search_hits, search_names, unique, write_pdf


def open_browse(page):
    drawer = page.get_by_role("button", name="Open menu", exact=True)
    if drawer.is_visible():
        drawer.click()
    page.get_by_role("link", name="Uploads").click()
    expect(page.get_by_role("heading", name="Uploads", exact=True)).to_be_visible()


def open_upload(page):
    open_browse(page)
    page.get_by_role("button", name="Upload PDFs", exact=True).first.click()
    expect(page.get_by_label("Target folder")).to_be_visible()


def select_folder(page, folder):
    """Pick a folder in the folder tree; under 1024px the tree sits in the closed Folders card."""
    show = page.get_by_role("button", name="Show folders", exact=True)
    if show.is_visible():
        show.click()
    tree = page.get_by_role("tree", name="Folders you can add to")
    parts = folder.split("/")
    for n in range(1, len(parts)):
        expand = tree.get_by_role("button", name="Expand " + "/".join(parts[:n]), exact=True)
        if expand.count():
            expand.click()
    tree.get_by_role("treeitem", name=folder, exact=True).press("Enter")
    expect(page.get_by_role("heading", name=f"Files in {folder}", exact=True)).to_be_visible()


def browse_folder(page, folder):
    page.get_by_role("button", name="Back to files").click()
    select_folder(page, folder)


def choose(page, folder, paths):
    page.get_by_label("Target folder").select_option(folder)
    page.get_by_label("Choose files").set_input_files([str(p) for p in paths])


def save(page, expected_summary=SUMMARY):
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text(expected_summary)).to_be_visible(timeout=30_000)


def file_row(page, name):
    return page.get_by_role("row").or_(page.get_by_role("listitem")).filter(
        has=page.get_by_role("button", name=f"Actions for {name}", exact=True)
    )


def file_action(page, name, action):
    trigger = file_row(page, name).get_by_role("button", name=f"Actions for {name}", exact=True)
    trigger.scroll_into_view_if_needed()
    trigger.click()
    page.get_by_role("menuitem", name=action, exact=True).click()
    return trigger


def upload_one(page, tmp_path, folder, name, sentence):
    path = write_pdf(tmp_path, name, [sentence])
    open_upload(page)
    choose(page, folder, [path])
    save(page, "1 ready")
    browse_folder(page, folder)
    expect(file_row(page, name)).to_contain_text("Ready")
    return path


def test_employee_has_no_upload_page(login):
    rohan = login("rohan")
    expect(rohan.get_by_role("link", name="Uploads")).to_have_count(0)
    rohan.goto("/upload")
    expect(rohan.get_by_text("Page not found")).to_be_visible()


def test_admin_upload_goes_to_admin(login):
    admin = login("admin")
    expect(admin.get_by_role("link", name="Uploads")).to_have_count(0)
    admin.goto("/upload")
    expect(admin).to_have_url(re.compile(r"/admin$"))


def test_hr_upload_reaches_only_its_audience(login, tmp_path):
    """S3 done-when path: HR adds a slip to HR/Payslips/Rohan; Rohan and HR find it, others don't."""
    name = unique("slip") + ".pdf"
    sentence = f"Net pay for November is {unique('amount')} rupees"
    meera = login("meera")
    open_upload(meera)
    choose(meera, "HR/Payslips/Rohan", [write_pdf(tmp_path, name, [sentence])])
    expect(meera.get_by_text("Who will see files in HR/Payslips/Rohan: meera, rohan")).to_be_visible()
    save(meera, "1 ready")
    browse_folder(meera, "HR/Payslips/Rohan")
    expect(file_row(meera, name)).to_contain_text("Ready")
    assert name in search_names(meera, sentence)
    assert name in search_names(login("rohan"), sentence)
    assert name not in search_names(login("ananya"), sentence)
    assert name not in search_names(login("finance_user"), sentence)


def test_everyone_folder_needs_the_tick_box(login, tmp_path):
    name = unique("policy") + ".pdf"
    sentence = f"Canteen opens at {unique('time')}"
    meera = login("meera")
    open_upload(meera)
    choose(meera, "Policies", [write_pdf(tmp_path, name, [sentence])])
    expect(meera.get_by_text("Who will see files in Policies: Everyone in the company")).to_be_visible()
    save_button = meera.get_by_role("button", name="Save", exact=True)
    expect(save_button).to_be_disabled()
    meera.get_by_label("I understand everyone in the company can read files in Policies").check()
    expect(save_button).to_be_enabled()
    save(meera, "1 ready")
    assert name in search_names(login("rohan"), sentence)


def test_same_name_offers_replace(login, tmp_path):
    name = unique("twice") + ".pdf"
    meera = login("meera")
    path = upload_one(meera, tmp_path, "HR", name, f"First copy {unique('x')}")
    open_upload(meera)
    choose(meera, "HR", [path])
    save(meera, "0 ready")
    row = meera.locator("main li").filter(has_text=name)
    expect(row).to_contain_text("A file with this name already exists in HR")
    expect(row.get_by_role("button", name="Replace")).to_be_visible()


def test_folder_pick_keeps_structure_and_lists_non_pdfs(login, tmp_path):
    folder = unique("Reviews")
    a_sentence, b_sentence = f"Review A {unique('a')}", f"Review B {unique('b')}"
    write_pdf(tmp_path, f"{folder}/a.pdf", [a_sentence])
    write_pdf(tmp_path, f"{folder}/sub/b.pdf", [b_sentence])
    (tmp_path / folder / "notes.txt").write_text("not a pdf")
    meera = login("meera")
    open_upload(meera)
    meera.get_by_label("Target folder").select_option("HR")
    meera.locator("input[webkitdirectory]").set_input_files(str(tmp_path / folder))
    expect(meera.locator("main li").filter(has_text="notes.txt")).to_contain_text("Not a PDF, not uploaded")
    save(meera, "2 ready, 0 unreadable, 1 not uploaded")
    browse_folder(meera, f"HR/{folder}")
    expect(meera.get_by_role("heading", name=f"Files in HR/{folder}", exact=True)).to_be_visible()
    select_folder(meera, f"HR/{folder}/sub")
    expect(meera.get_by_role("heading", name=f"Files in HR/{folder}/sub", exact=True)).to_be_visible()
    assert "b.pdf" in search_names(meera, b_sentence)


@pytest.mark.parametrize("width,height", [(1280, 720), (360, 740)])
def test_delete_asks_on_screen_and_removes_from_search(login, tmp_path, width, height):
    name = unique("gone") + ".pdf"
    sentence = f"Old memo {unique('memo')}"
    meera = login("meera", width, height)
    upload_one(meera, tmp_path, "HR", name, sentence)
    delete = file_action(meera, name, "Delete")
    dialog = meera.get_by_role("dialog")
    expect(dialog).to_contain_text(f"Delete {name}?")
    # Focus moves into the dialog a moment after it opens (slow machines show this), so wait for it.
    # Selector-based wait: the server's CSP forbids eval, which wait_for_function with a string needs.
    expect(dialog.locator(":focus")).to_have_count(1)
    box = dialog.bounding_box()
    assert box and box["y"] >= 0 and box["y"] + box["height"] <= height, box
    meera.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(delete).to_be_focused()
    file_action(meera, name, "Delete")
    meera.get_by_role("button", name="Confirm delete").click()
    expect(file_row(meera, name)).to_have_count(0)
    assert name not in search_names(meera, sentence)
    assert no_sideways_scroll(meera)


def test_move_shows_new_audience_and_search_follows(login, tmp_path):
    name = unique("moving") + ".pdf"
    sentence = f"Shift roster {unique('roster')}"
    meera = login("meera")
    upload_one(meera, tmp_path, "HR", name, sentence)
    rohan = login("rohan")
    assert name not in search_names(rohan, sentence)
    file_action(meera, name, "Move")
    dialog = meera.get_by_role("dialog")
    dialog.get_by_label("Target folder").select_option("HR/Payslips/Rohan")
    expect(dialog).to_contain_text("Who can see it: meera, rohan")
    dialog.get_by_role("button", name="Confirm move").click()
    expect(dialog).to_have_count(0)
    assert name in search_names(rohan, sentence)


def test_replace_swaps_the_content(login, tmp_path):
    name = unique("versioned") + ".pdf"
    old, new = f"Version one {unique('v1')}", f"Version two {unique('v2')}"
    meera = login("meera")
    upload_one(meera, tmp_path, "HR", name, old)
    replacement = write_pdf(tmp_path / "new", name, [new])
    file_action(meera, name, "Replace")
    dialog = meera.get_by_role("dialog")
    dialog.get_by_label("Replacement PDF").set_input_files(str(replacement))
    expect(dialog).to_contain_text("Who can see it: meera")
    dialog.get_by_role("button", name="Confirm replace").click()
    expect(dialog).to_have_count(0)
    texts = [hit["text"] for hit in search_hits(meera, new) if hit["name"] == name]
    assert texts and all(new in text and old not in text for text in texts), texts


def test_upload_page_fits_a_phone(login):
    meera = login("meera", 360, 740)
    open_browse(meera)
    assert no_sideways_scroll(meera)
    meera.get_by_role("button", name="Grid view").click()
    assert no_sideways_scroll(meera)
    meera.get_by_role("button", name="List view").click()
    assert no_sideways_scroll(meera)
    select_folder(meera, "HR")
    meera.get_by_role("button", name="Upload PDFs", exact=True).first.click()
    expect(meera.get_by_label("Target folder")).to_have_value("HR")
    expect(meera.get_by_label("New subfolder")).to_have_count(0)
    assert no_sideways_scroll(meera)


def test_replace_takes_the_new_name(login, tmp_path):
    """D61: Replace renames the file; a name already used in the folder is refused and nothing changes."""
    old_name, new_name, other_name = (unique(x) + ".pdf" for x in ("before", "after", "taken"))
    old, new = f"Old text {unique('o')}", f"New text {unique('n')}"
    meera = login("meera")
    upload_one(meera, tmp_path, "HR", old_name, old)
    upload_one(meera, tmp_path, "HR", other_name, f"Other file {unique('f')}")
    clash = write_pdf(tmp_path / "clash", other_name, [new])
    renamed = write_pdf(tmp_path / "renamed", new_name, [new])

    file_action(meera, old_name, "Replace")
    dialog = meera.get_by_role("dialog")
    dialog.get_by_label("Replacement PDF").set_input_files(str(clash))
    expect(dialog).to_contain_text(f"New name: {other_name}")
    dialog.get_by_role("button", name="Confirm replace").click()
    expect(dialog).to_contain_text("already exists")
    assert old_name in search_names(meera, old)

    dialog.get_by_label("Replacement PDF").set_input_files(str(renamed))
    expect(dialog).to_contain_text(f"New name: {new_name}")
    dialog.get_by_role("button", name="Confirm replace").click()
    expect(dialog).to_have_count(0)
    expect(file_row(meera, new_name)).to_contain_text("Ready")
    expect(file_row(meera, old_name)).to_have_count(0)
    assert new_name in search_names(meera, new)
    assert old_name not in search_names(meera, new)


def test_same_file_can_be_picked_again_after_saving(login, tmp_path):
    name = unique("again") + ".pdf"
    meera = login("meera")
    path = write_pdf(tmp_path, name, [f"Picked twice {unique('p')}"])
    open_upload(meera)
    choose(meera, "HR", [path])
    save(meera, "1 ready")
    meera.get_by_label("Choose files").set_input_files([str(path)])
    save_button = meera.get_by_role("button", name="Save", exact=True)
    expect(save_button).to_be_enabled()
    expect(meera.locator("main li").filter(has_text=name)).to_contain_text("Waiting")
    browse_folder(meera, "HR")
    expect(file_row(meera, name)).to_contain_text("Ready")


@pytest.mark.parametrize("width,height", [(1280, 720), (360, 740)])
def test_folder_tree_counts_subfolders(login, width, height):
    meera = login("meera", width, height)
    open_browse(meera)
    expect(meera.get_by_role("button", name=re.compile(r"^All folders"))).to_have_count(0)
    payslips = meera.get_by_role("list", name="Recent folders").get_by_role("button", name=re.compile(r"^HR · Payslips"))
    expect(payslips.locator("img")).to_have_attribute("src", re.compile(r"folder-3d-teal"))
    expect(payslips).to_contain_text(re.compile(r"\d+ files"))
    expect(payslips).to_contain_text("Varies inside")
    expect(payslips).not_to_contain_text("Empty")
    rohan = meera.get_by_role("list", name="Recent folders").get_by_role("button", name=re.compile(r"^Payslips · Rohan"))
    expect(rohan).not_to_contain_text("Varies inside")
    expect(rohan.locator("img")).to_have_attribute("src", re.compile(r"folder-3d-navy"))
    select_folder(meera, "HR/Payslips/Rohan")
    tree = meera.get_by_role("tree", name="Folders you can add to")
    expect(tree.get_by_role("treeitem", name="HR/Payslips", exact=True)).to_have_attribute("aria-expanded", "true")
    item = tree.get_by_role("treeitem", name="HR/Payslips/Rohan", exact=True)
    expect(item).to_have_attribute("aria-selected", "true")
    item.press("ArrowLeft")
    expect(tree.get_by_role("treeitem", name="HR/Payslips", exact=True)).to_be_focused()
    assert no_sideways_scroll(meera)


def test_new_folder_names_its_readers(login):
    meera = login("meera")
    open_browse(meera)
    select_folder(meera, "HR/Payslips/Rohan")
    meera.get_by_role("button", name="New folder", exact=True).click()
    dialog = meera.get_by_role("dialog")
    dialog.get_by_label("Folder name").fill(unique("Bonus"))
    expect(dialog).to_contain_text("Who can read it: meera, rohan")
    expect(dialog).not_to_contain_text("same as")
    dialog.get_by_role("button", name="Cancel").click()


@pytest.mark.parametrize("width,height", [(1280, 720), (360, 740)])
def test_files_added_in_goes_then_select_all_delete_and_delete_folder(login, tmp_path, width, height):
    meera = login("meera", width=width, height=height)
    open_browse(meera)
    folder = "HR/" + unique("Bulk")
    status = meera.evaluate("""async folder => {
        const me = await (await fetch('/api/me')).json()
        return (await fetch('/api/folders', {method: 'POST', body: JSON.stringify({folder}),
          headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token}})).status }""", folder)
    assert status == 201
    meera.reload()
    expect(meera.get_by_role("heading", name=re.compile("^Files in"))).to_be_visible()
    select_folder(meera, folder)
    names = [unique("bulk") + ".pdf" for _ in range(3)]
    paths = [str(write_pdf(tmp_path, name, ["Bulk delete sentinel " + name])) for name in names]
    meera.get_by_role("button", name="Upload PDFs", exact=True).first.click()
    # The second choice used to replace the first and leave Save off for good.
    meera.get_by_label("Choose files").set_input_files(paths[:2])
    expect(meera.get_by_role("heading", name="2 files chosen")).to_be_visible()
    meera.get_by_label("Choose files").set_input_files(paths[2:])
    expect(meera.get_by_role("heading", name="3 files chosen")).to_be_visible()
    meera.get_by_role("button", name="Save", exact=True).click()
    expect(meera.get_by_text("3 ready, 0 unreadable, 0 not uploaded")).to_be_visible(timeout=30_000)
    meera.get_by_role("button", name="Back to files").click()
    expect(meera.get_by_role("button", name="Delete folder", exact=True)).to_be_disabled()
    meera.get_by_label("Select all (3)").check()
    meera.get_by_role("button", name="Delete selected", exact=True).click()
    dialog = meera.get_by_role("dialog", name="Delete 3 files?")
    for name in names:
        expect(dialog.get_by_text(name)).to_be_visible()
    assert no_sideways_scroll(meera)
    dialog.get_by_role("button", name="Delete 3 files").click()
    expect(dialog).to_be_hidden(timeout=30_000)
    assert not set(names) & set(search_names(meera, "Bulk delete sentinel " + names[0]))
    meera.get_by_role("button", name="Delete folder", exact=True).click()
    meera.get_by_role("button", name="Confirm delete", exact=True).click()
    expect(meera.get_by_role("heading", name="Files in " + folder)).to_have_count(0)
