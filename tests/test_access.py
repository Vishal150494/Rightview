from importlib import reload
from pathlib import Path

import pytest

from rightview import access
from scripts.setup_demo import DEMO_USERS


SETTINGS = Path(__file__).resolve().parents[1] / "config" / "folder_rules.yaml"
USERS = {
    name: {"roles": roles, "employee_folder": folder}
    for name, roles, folder, _ in DEMO_USERS
}

# Each row lists all allowed usernames. Every other demo user must be denied.
READ = {
    "Policies/01_Leave_Policy_2026.pdf": set(USERS) - {"admin"},
    "Policies/02_Travel_and_Expense_Policy.pdf": set(USERS) - {"admin"},
    "Policies/03_Employee_Directory.pdf": set(USERS) - {"admin"},
    "HR/Payslips/Ananya/04_Salary_Slip_Oct2026_Ananya_Rao.pdf": {"ananya", "meera"},
    "HR/Payslips/Rohan/05_Salary_Slip_Oct2026_Rohan_Mehta.pdf": {"rohan", "meera"},
    "HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf": {"meera"},
    "Finance/Contracts/07_Supply_Contract_Deccan_Steel.pdf": {"finance_user"},
    "Finance/Invoices/08_Invoice_DSS-2026-0917.pdf": {"finance_user"},
    "Policies/09_Overtime_and_Shift_Policy_2027.pdf": set(USERS) - {"admin"},
    "Policies/10_Holiday_List_2027.pdf": set(USERS) - {"admin"},
    "HR/11_Hiring_Plan_Q1_2027.pdf": {"meera"},
    "HR/Compensation/12_Salary_Revision_2027.pdf": {"meera"},
    "HR/Payslips/Rohan/13_Salary_Slip_Nov2026_Rohan_Mehta.pdf": {"rohan", "meera"},
    "HR/Payslips/Ananya/14_Salary_Slip_Nov2026_Ananya_Rao.pdf": {"ananya", "meera"},
    "Finance/Orders/15_Purchase_Order_SPT-PO-2026-0538.pdf": {"finance_user"},
    "Finance/Reports/16_Management_Accounts_Q2_FY2026-27.pdf": {"finance_user"},
    "Archive/17_Bonus_Register_2025.pdf": set(),
    "Unmapped/test.pdf": set(),
    "test.pdf": set(),
}
ADD = {
    "": set(),
    "Policies/": {"meera"},
    "HR/": {"meera"},
    "HR/Reviews/": {"meera"},
    "HR/Compensation/": {"meera"},
    "HR/Payslips/": {"meera"},
    "HR/Payslips/Ananya/": {"meera"},
    "HR/Payslips/Rohan/": {"meera"},
    "Finance/": {"finance_user"},
    "Finance/Contracts/": {"finance_user"},
    "Finance/Invoices/": {"finance_user"},
    "Finance/Orders/": {"finance_user"},
    "Finance/Reports/": {"finance_user"},
    "Archive/": set(),
    "Unmapped/": set(),
}


@pytest.mark.parametrize("username", USERS)
@pytest.mark.parametrize("file", READ)
def test_read_matrix(username, file):
    access.load_rules(SETTINGS, USERS)
    assert access.may_read(username, file) is (username in READ[file])


@pytest.mark.parametrize("username", USERS)
@pytest.mark.parametrize("folder", ADD)
def test_add_matrix(username, folder):
    access.load_rules(SETTINGS, USERS)
    assert access.may_add(username, folder) is (username in ADD[folder])


@pytest.mark.parametrize("folder", [
    "HR/../Policies/",
    "HR/../../Policies/",
    "C:/Policies/",
    "/Policies/",
    "other/Policies/",
    "policies/",
    "PoliciesX/",
])
def test_denied_paths(folder):
    access.load_rules(SETTINGS, USERS)
    for username in USERS:
        assert not access.may_read(username, folder + "test.pdf")
        assert not access.may_add(username, folder)


def test_demo_prefix_is_not_the_store_root():
    access.load_rules(SETTINGS, USERS)
    assert not access.may_read("rohan", "demo/Policies/x.pdf")
    assert not access.may_add("meera", "demo/Policies/")


def test_backslashes():
    access.load_rules(SETTINGS, USERS)
    assert access.may_read("rohan", r"HR\Payslips\Rohan\test.pdf")
    assert access.may_add("meera", r"HR\Reviews")


def test_different_case_inherits_from_hr():
    access.load_rules(SETTINGS, USERS)
    folder = "HR/Payslips/rohan/"
    assert access.may_read("meera", folder + "test.pdf")
    assert not access.may_read("rohan", folder + "test.pdf")
    assert access.may_add("meera", folder)
    assert not access.may_add("rohan", folder)


def test_same_filename_different_folders():
    access.load_rules(SETTINGS, USERS)
    policy = "Policies/test.pdf"
    invoice = "Finance/Invoices/test.pdf"
    assert access.may_read("rohan", policy)
    assert not access.may_read("rohan", invoice)
    assert access.may_read("finance_user", policy)
    assert access.may_read("finance_user", invoice)


def test_admin_plus_hr_is_invalid():
    users = {**USERS, "admin": {"roles": ["Admin", "HR"], "employee_folder": None}}
    with pytest.raises(access.SettingsError, match="Admin must be the only role"):
        access.load_rules(SETTINGS, users)
    assert not access.may_read("meera", "Policies/x.pdf")


def test_everyone_excludes_admin(tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_text("Policies: {read: [everyone], add: [everyone]}\n")
    access.load_rules(rules, USERS)
    path = "Policies/01_Leave_Policy_2026.pdf"
    assert not access.has_read_grant("admin", [(path, ["everyone"])])
    assert not access.may_read("admin", path, ["everyone"])
    assert access.may_read("rohan", path, ["everyone"])
    assert not access.may_add("admin", "Policies")
    assert not access.may_move("admin", "Policies", "Policies/Sub")


def test_management_only_gets_everyone_grants():
    users = {**USERS, "admin": {"roles": ["Management"], "employee_folder": None}}
    access.load_rules(SETTINGS, users)
    for file in READ:
        assert access.may_read("admin", file) is file.startswith("Policies/")
    for folder in ADD:
        assert not access.may_add("admin", folder)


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
    assert access.may_read("meera", "HR/Reviews/test.pdf") is read
    assert access.may_add("meera", "HR/Reviews/") is add


def test_edit_takes_effect_on_explicit_reload(tmp_path):
    settings = tmp_path / "rules.yaml"
    settings.write_text("Policies: {read: [everyone], add: [role:HR]}\n", encoding="utf-8")
    access.load_rules(settings, USERS)
    file = "Policies/test.pdf"
    assert access.may_read("rohan", file)
    assert access.may_add("meera", "Policies/")

    settings.write_text("Policies: {read: [role:HR], add: [role:HR]}\n", encoding="utf-8")
    assert access.may_read("rohan", file)
    access.load_rules(settings, USERS)
    assert not access.may_read("rohan", file)
    assert access.may_read("meera", file)
    assert access.may_add("meera", "Policies/")
    assert not access.may_add("rohan", "Policies/")


@pytest.mark.parametrize("previously_loaded", [False, True], ids=["startup", "reload"])
@pytest.mark.parametrize(("invalid_rule", "error"), [
    ("HR: [", "YAML|parse|syntax"),
    ("HR: {add: [role:UnknownRole]}", "UnknownRole"),
    ("HR: {add: [role:Admin]}", "role:Admin"),
    ("HR: {add: [user:admin]}", "user:admin"),
    ("HR: {read: [user:unknown_user]}", "unknown_user"),
    ("Policies: {read: []}", "duplicate"),
    ("HR/Payslips/Rohan: {read: [user:ananya]}", "Rohan|ananya"),
])
def test_invalid_settings_deny_all(tmp_path, previously_loaded, invalid_rule, error):
    reload(access)
    if previously_loaded:
        access.load_rules(SETTINGS, USERS)
        assert access.may_read("rohan", "Policies/test.pdf")
        assert access.may_add("meera", "Policies/")

    settings = tmp_path / "rules.yaml"
    settings.write_text(
        "Policies: {read: [everyone], add: [role:HR]}\n" + invalid_rule + "\n",
        encoding="utf-8",
    )
    with pytest.raises(access.SettingsError, match="(?i)" + error):
        access.load_rules(settings, USERS)
    for username in USERS:
        for file in READ:
            assert not access.may_read(username, file)
        for folder in ADD:
            assert not access.may_add(username, folder)


def test_replace_and_delete_use_folder_add_rights():
    access.load_rules(SETTINGS, USERS)
    assert access.may_add("meera", "HR/Reviews/")
    assert not access.may_add("rohan", "HR/Payslips/Rohan/")


@pytest.mark.parametrize(("source", "destination", "allowed"), [
    ("HR/Reviews/", "Policies/", True),
    ("HR/Reviews/", "Finance/", False),
    ("Finance/", "HR/Reviews/", False),
])
def test_move_requires_add_in_both_folders(source, destination, allowed):
    access.load_rules(SETTINGS, USERS)
    assert access.may_move("meera", source, destination) is allowed
