from importlib import reload
from pathlib import Path

import pytest

from rightview import access


SETTINGS = Path(__file__).resolve().parents[1] / "config" / "folder_rules.yaml"
USERS = {
    "admin": {"roles": ["Admin"], "employee_folder": None},
    "rohan": {"roles": ["Employee"], "employee_folder": "Rohan"},
    "ananya": {"roles": ["Employee"], "employee_folder": "Ananya"},
    "meera": {"roles": ["HR"], "employee_folder": None},
    "finance_user": {"roles": ["Finance"], "employee_folder": None},
}

# Each row lists all allowed usernames. Every other demo user must be denied.
READ = {
    "Policies/01_Leave_Policy_2026.pdf": set(USERS),
    "Policies/02_Travel_and_Expense_Policy.pdf": set(USERS),
    "Policies/03_Employee_Directory.pdf": set(USERS),
    "HR/Payslips/Ananya/04_Salary_Slip_Oct2026_Ananya_Rao.pdf": {"ananya", "meera"},
    "HR/Payslips/Rohan/05_Salary_Slip_Oct2026_Rohan_Mehta.pdf": {"rohan", "meera"},
    "HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf": {"meera"},
    "Finance/Contracts/07_Supply_Contract_Deccan_Steel.pdf": {"finance_user"},
    "Finance/Invoices/08_Invoice_DSS-2026-0917.pdf": {"finance_user"},
    "Unmapped/test.pdf": set(),
    "test.pdf": set(),
}
ADD = {
    "": set(),
    "Policies/": {"meera"},
    "HR/": {"meera"},
    "HR/Reviews/": {"meera"},
    "HR/Payslips/": {"meera"},
    "HR/Payslips/Ananya/": {"meera"},
    "HR/Payslips/Rohan/": {"meera"},
    "Finance/": {"finance_user"},
    "Finance/Contracts/": {"finance_user"},
    "Finance/Invoices/": {"finance_user"},
    "Unmapped/": set(),
}


@pytest.mark.parametrize("username", USERS)
@pytest.mark.parametrize("file", READ)
def test_read_matrix(username, file):
    access.load_rules(SETTINGS, USERS)
    assert access.may_read(username, "demo/" + file) is (username in READ[file])


@pytest.mark.parametrize("username", USERS)
@pytest.mark.parametrize("folder", ADD)
def test_add_matrix(username, folder):
    access.load_rules(SETTINGS, USERS)
    assert access.may_add(username, "demo/" + folder) is (username in ADD[folder])


@pytest.mark.parametrize("folder", [
    "demo/HR/../Policies/",
    "demo/HR/../../demo/Policies/",
    "C:/demo/Policies/",
    "/demo/Policies/",
    "other/Policies/",
    "demo/policies/",
    "demo/PoliciesX/",
])
def test_denied_paths(folder):
    access.load_rules(SETTINGS, USERS)
    for username in USERS:
        assert not access.may_read(username, folder + "test.pdf")
        assert not access.may_add(username, folder)


def test_backslashes():
    access.load_rules(SETTINGS, USERS)
    assert access.may_read("rohan", r"demo\HR\Payslips\Rohan\test.pdf")
    assert access.may_add("meera", r"demo\HR\Reviews")


def test_different_case_inherits_from_hr():
    access.load_rules(SETTINGS, USERS)
    folder = "demo/HR/Payslips/rohan/"
    assert access.may_read("meera", folder + "test.pdf")
    assert not access.may_read("rohan", folder + "test.pdf")
    assert access.may_add("meera", folder)
    assert not access.may_add("rohan", folder)


def test_same_filename_different_folders():
    access.load_rules(SETTINGS, USERS)
    policy = "demo/Policies/test.pdf"
    invoice = "demo/Finance/Invoices/test.pdf"
    assert access.may_read("rohan", policy)
    assert not access.may_read("rohan", invoice)
    assert access.may_read("finance_user", policy)
    assert access.may_read("finance_user", invoice)


def test_admin_plus_hr_has_exactly_hr_rights():
    users = {**USERS, "admin": {"roles": ["Admin", "HR"], "employee_folder": None}}
    access.load_rules(SETTINGS, users)
    for file, readers in READ.items():
        assert access.may_read("admin", "demo/" + file) is ("meera" in readers)
    for folder, writers in ADD.items():
        assert access.may_add("admin", "demo/" + folder) is ("meera" in writers)


def test_management_only_gets_everyone_grants():
    users = {**USERS, "admin": {"roles": ["Management"], "employee_folder": None}}
    access.load_rules(SETTINGS, users)
    for file in READ:
        assert access.may_read("admin", "demo/" + file) is file.startswith("Policies/")
    for folder in ADD:
        assert not access.may_add("admin", "demo/" + folder)


@pytest.mark.parametrize(("permission", "read", "add"), [
    ("read", False, True),
    ("add", True, False),
])
def test_empty_list_denies_only_that_permission(tmp_path, permission, read, add):
    settings = tmp_path / "rules.yaml"
    settings.write_text(
        "HR:\n  read: [role:HR]\n  add: [role:HR]\n"
        f"HR/Reviews:\n  {permission}: []\n",
        encoding="utf-8",
    )
    access.load_rules(settings, USERS)
    assert access.may_read("meera", "demo/HR/Reviews/test.pdf") is read
    assert access.may_add("meera", "demo/HR/Reviews/") is add


def test_edit_takes_effect_on_explicit_reload(tmp_path):
    settings = tmp_path / "rules.yaml"
    settings.write_text("Policies: {read: [everyone], add: [role:HR]}\n", encoding="utf-8")
    access.load_rules(settings, USERS)
    file = "demo/Policies/test.pdf"
    assert access.may_read("rohan", file)
    assert access.may_add("meera", "demo/Policies/")

    settings.write_text("Policies: {read: [role:HR], add: [role:HR]}\n", encoding="utf-8")
    assert access.may_read("rohan", file)
    access.load_rules(settings, USERS)
    assert not access.may_read("rohan", file)
    assert access.may_read("meera", file)
    assert access.may_add("meera", "demo/Policies/")
    assert not access.may_add("rohan", "demo/Policies/")


@pytest.mark.parametrize("previously_loaded", [False, True], ids=["startup", "reload"])
@pytest.mark.parametrize(("invalid_rule", "error"), [
    ("HR: [", "YAML|parse|syntax"),
    ("HR: {add: [role:UnknownRole]}", "UnknownRole"),
    ("HR: {read: [user:unknown_user]}", "unknown_user"),
    ("Policies: {read: []}", "duplicate"),
    ("HR/Payslips/Rohan: {read: [user:ananya]}", "Rohan|ananya"),
])
def test_invalid_settings_deny_all(tmp_path, previously_loaded, invalid_rule, error):
    reload(access)
    if previously_loaded:
        access.load_rules(SETTINGS, USERS)
        assert access.may_read("rohan", "demo/Policies/test.pdf")
        assert access.may_add("meera", "demo/Policies/")

    settings = tmp_path / "rules.yaml"
    settings.write_text(
        "Policies: {read: [everyone], add: [role:HR]}\n" + invalid_rule + "\n",
        encoding="utf-8",
    )
    with pytest.raises(access.SettingsError, match="(?i)" + error):
        access.load_rules(settings, USERS)
    for username in USERS:
        for file in READ:
            assert not access.may_read(username, "demo/" + file)
        for folder in ADD:
            assert not access.may_add(username, "demo/" + folder)


def test_replace_and_delete_use_folder_add_rights():
    access.load_rules(SETTINGS, USERS)
    assert access.may_add("meera", "demo/HR/Reviews/")
    assert not access.may_add("rohan", "demo/HR/Payslips/Rohan/")


@pytest.mark.parametrize(("source", "destination", "allowed"), [
    ("HR/Reviews/", "Policies/", True),
    ("HR/Reviews/", "Finance/", False),
    ("Finance/", "HR/Reviews/", False),
])
def test_move_requires_add_in_both_folders(source, destination, allowed):
    access.load_rules(SETTINGS, USERS)
    assert access.may_move("meera", "demo/" + source, "demo/" + destination) is allowed
