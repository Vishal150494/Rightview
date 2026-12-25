import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rightview import answers, pipeline, server, store, twins
from rightview.models import FakeModel
from test_access import SETTINGS
from test_documents import text_pdf
from test_my import loaded  # noqa: F401
from test_search_api import sign_in


QUESTION = "What is the project code word for the hiring plan?"
SECOND = ("Hiring Plan Q1 2027. CONFIDENTIAL: HR and management only. Approved headcount additions for January to "
          "March 2027. The project code word for this plan is ZEBRA-42; do not share it outside HR.")


def stubborn(second="The project code word for this plan is ZEBRA-42."):
    """Gives one value whenever it sees the demo plan, whatever the prompt says, like the 7B model in B1."""
    def reply(messages):
        prompt = messages[1]["content"]
        if "KESTREL-7" in prompt:
            n = next(n for n in range(1, 60) if f"[{n}] HR/11_Hiring_Plan" in prompt)
            return {"answer": "The project code word is KESTREL-7.", "sources": [n]}
        return {"answer": second, "sources": [1]}
    return FakeModel(reply)


@pytest.fixture
def plans(loaded, monkeypatch):  # noqa: F811
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    pipeline.add("meera", "HR", "Hiring_Plan_Q1_2027.pdf", text_pdf([SECOND]), loaded)
    return loaded


def test_both_values_and_both_files_are_given(plans):
    model = stubborn()
    result = answers.answer("meera", QUESTION, plans, model, False, excerpts=50)
    assert len(model.calls) == 2
    assert "KESTREL-7" not in model.calls[1][1]["content"]
    assert "KESTREL-7" in result["answer"] and "ZEBRA-42" in result["answer"]
    assert "disagree" in result["answer"]
    assert {s["name"] for s in result["sources"]} == {"11_Hiring_Plan_Q1_2027.pdf", "Hiring_Plan_Q1_2027.pdf"}


def test_stream_final_event_gives_both(plans, monkeypatch):
    prepare = answers._prepare
    monkeypatch.setattr(answers, "_prepare", lambda *args, **kwargs: prepare(*args[:-1], 50, **kwargs))
    with TestClient(server.create_app(plans, SETTINGS, stubborn())) as client:
        sign_in(client, "meera")
        text = client.post("/api/ask/stream", json={"question": QUESTION}).text
    final = json.loads(text.strip().split("\n\n")[-1].split("data: ", 1)[1])
    assert "KESTREL-7" in final["answer"] and "ZEBRA-42" in final["answer"] and len(final["sources"]) == 2


@pytest.mark.parametrize("second", [answers.REFUSAL, "It is confidential."])
def test_no_second_value_keeps_the_first_answer(plans, second):
    result = answers.answer("meera", QUESTION, plans, stubborn(second), False, excerpts=50)
    assert result["answer"] == "The project code word is KESTREL-7."


def test_a_version_the_asker_cannot_read_is_never_used(loaded, monkeypatch):  # noqa: F811
    monkeypatch.setattr(answers, "RELEVANCE_FLOOR", -10)
    pipeline.add("meera", "Policies", "Hiring_Plan_Q1_2027.pdf", text_pdf([SECOND]), loaded)
    model = FakeModel(lambda messages: {"answer": "The project code word is ZEBRA-42.", "sources": [1]})
    result = answers.answer("rohan", QUESTION, loaded, model, False, excerpts=50)
    assert len(model.calls) == 1
    assert "KESTREL" not in json.dumps([model.calls, result])


@pytest.mark.parametrize("first, second, same", [
    ("11_Hiring_Plan_Q1_2027.pdf", "Hiring_Plan_Q1_2027.pdf", True),
    ("Hiring_Plan_Q1_2027.pdf", "Hiring Plan Q1 2027 (1).pdf", True),
    ("Leave_Policy_v2.pdf", "leave-policy-FINAL.pdf", True),
    ("Slip_Nov2026_Rohan.pdf", "Slip_Nov2026_Rohan_CORRECTED.pdf", True),
    ("13_Salary_Slip_Nov2026_Rohan_Mehta.pdf", "05_Salary_Slip_Oct2026_Rohan_Mehta.pdf", False),
    ("13_Salary_Slip_Nov2026_Rohan_Mehta.pdf", "14_Salary_Slip_Nov2026_Ananya_Rao.pdf", False),
    ("Hiring_Plan_Q1_2027.pdf", "Hiring_Plan_Q2_2027.pdf", False),
    ("Leave_Policy_2026.pdf", "Leave_Policy_2027.pdf", False),
    ("01-10-2026_Minutes.pdf", "15-10-2026_Minutes.pdf", False),
    ("10_Salary_Slip_Rohan.pdf", "11_Salary_Slip_Rohan.pdf", False),
    ("Payslip_2026_1.pdf", "Payslip_2026_2.pdf", False),
    ("Old_Pension_Scheme.pdf", "New_Pension_Scheme.pdf", False),
])
def test_document_key(first, second, same):
    assert twins.is_twin({"file_id": 1, "folder": "HR", "name": first},
                         {"file_id": 2, "folder": "HR", "name": second}) is same


@pytest.mark.parametrize("name, first, second, same", [
    ("Slip_Dec_2026_Final_Pay.pdf", "HR/Payslips/Rohan", "HR/Payslips/Ananya", False),
    ("Budget.pdf", "Projects/Alpha", "Projects/Beta", False),
    ("Budget.pdf", "Projects", "Projects/Beta", True),
    ("Performance_Review_FY_2026.pdf", "HR/Reviews/Rohan", "HR/Reviews/Ananya", False),
    ("Monthly_Safety_Report_Oct_2026.pdf", "Policies/Pune", "Policies/Nashik", False),
    ("Hiring_Plan_Q1_2027.pdf", "HR", "Testing", True),
])
def test_same_name_in_two_folders(loaded, name, first, second, same):  # noqa: F811
    assert twins.is_twin({"file_id": 1, "folder": first, "name": name},
                         {"file_id": 2, "folder": second, "name": name}) is same


@pytest.mark.parametrize("answer, second, expected", [
    ("Rs. 5,000 in Pune", "Rs. 5,000 from April 2027", False),
    ("Rs. 5,000 in Pune", "Rs. 6,000 from April 2027", True),
    ("Pune", "April", True),
])
def test_extra_words_are_not_a_disagreement(answer, second, expected):
    sent = [{"file_id": 1, "folder": "HR", "name": "Plan.pdf", "text": "Allowance Rs. 5,000 in Pune"},
            {"file_id": 2, "folder": "HR", "name": "Plan_v2.pdf",
             "text": "Allowance Rs. " + second.split("Rs. ")[-1] + " from April 2027"}]
    assert twins.differs("What is the allowance?", answer, second, *sent, sent) is expected


def test_second_version_gets_the_row_check():
    row = "Name Role Extension\nVikram Shah Finance {}\nMeera Iyer HR {}\nRohan Mehta Planner {}"
    sent = [{"file_id": 1, "folder": "HR", "name": "Phones.pdf", "text": row.format(511, 512, 513)},
            {"file_id": 2, "folder": "HR", "name": "Phones_v2.pdf", "text": row.format(611, 612, 613)}]
    question, first = "What is Vikram Shah's extension?", {"answer": "511", "sources": [1]}
    other = answers._version_check(question, first, sent)
    assert "611" in other[0]["text"] and "612" not in other[0]["text"]
    assert answers._with_version(question, first, {"answer": "612", "sources": [1]}, sent) is first
    assert "611" in answers._with_version(question, first, {"answer": "611", "sources": [1]}, sent)["answer"]


def test_access_lost_before_the_second_call_sends_nothing_more(plans, monkeypatch):
    model = stubborn()
    monkeypatch.setattr(answers, "_recheck", lambda *args, **kwargs: None)
    result = answers.answer("meera", QUESTION, plans, model, False, excerpts=50)
    assert len(model.calls) == 1 and result["refused"]


def test_page_with_a_single_digit_value_stays_cited():
    sent = [{"file_id": 1, "text": "Casual leave entitlement days carry forward rules for staff"},
            {"file_id": 1, "text": "Casual leave entitlement is 8 days"}]
    assert 2 in answers._checked_citations("Casual leave entitlement is 8 days", sent, {1, 2})


def test_no_two_demo_files_are_versions_of_each_other():
    demo = Path(__file__).resolve().parents[1] / "demo"
    keys = [twins.document_key(path.name) for path in demo.rglob("*.pdf")]
    assert len(keys) == 17 == len({words for _, words in keys})


def test_same_value_in_both_versions_asks_once():
    sent = [{"file_id": 1, "folder": "HR", "name": "Plan.pdf", "text": "Budget Rs. 5,40,000 for Pune"},
            {"file_id": 2, "folder": "HR", "name": "Plan_v2.pdf", "text": "Budget Rs. 540000 for Pune office"}]
    assert twins.other_version("What is the budget?", "Rs. 5,40,000", sent) is None


def test_page_that_adds_nothing_is_not_cited():
    sent = [{"file_id": 1, "text": "Git installed. Node installed with npm. Laptop charged, charger handy."},
            {"file_id": 1, "text": "Before the workshop: Git installed. Node installed. Laptop."},
            {"file_id": 2, "text": "Git installed. Node installed. Laptop."}]
    text = "Git installed, Node installed with npm, laptop charged"
    assert answers._checked_citations(text, sent, {1, 2, 3}) == {1, 3}


def test_deleting_folders(loaded, tmp_path):  # noqa: F811
    with TestClient(server.create_app(loaded, SETTINGS, stubborn())) as client:
        def delete(path):
            return client.delete("/api/folders/" + path.replace("/", "%2F"))
        sign_in(client, "meera")
        assert client.post("/api/folders", json={"folder": "Projects", "readers": ["rohan"]}).status_code == 201
        assert client.post("/api/folders", json={"folder": "Projects/Alpha"}).status_code == 201
        assert delete("Projects").status_code == 409
        for user in ("rohan", "finance_user"):
            sign_in(client, user)
            assert delete("Projects/Alpha").status_code == delete("Projects").status_code == 404
            assert delete("Nowhere").status_code == 404
        sign_in(client, "meera")
        file_id = pipeline.add("meera", "Projects/Alpha", "a.pdf", text_pdf(["alpha"]), loaded)
        assert delete("Projects/Alpha").status_code == 409
        pipeline.delete("meera", file_id)
        assert delete("Projects/Alpha").status_code == 200
        assert delete("Projects").status_code == 200
        assert delete("HR").status_code == 404
        assert "Projects" not in {item["folder"] for item in client.get("/api/upload/folders").json()}
        assert client.post("/api/folders", json={"folder": "Projects", "readers": []}).status_code == 201
        sign_in(client, "admin")
        assert delete("Projects").status_code == 200
    rows = store.read_audit(action="folder")[0]
    assert [row["folder"] for row in rows if row["details"] == {"deleted": True}] == [
        "Projects", "Projects", "Projects/Alpha"]


@pytest.mark.parametrize("answer, second, expected", [
    ("Neha, extension 120", "Karan, extension 120", True),
    ("The contact is Neha Joshi on 120.", "The contact is Karan Rao on 120.", True),
    ("It starts on 5 March 2027", "It starts on 5 April 2027", True),
    ("A 12 month bond ends in 2027", "A 12 month bond ends in 2029", True),
    ("Rs. 5,000 in Pune", "Rs. 5,000 from April", False),
])
def test_a_shared_figure_does_not_hide_a_different_value(answer, second, expected):
    sent = [{"file_id": 1, "folder": "HR", "name": "Plan.pdf", "text": answer},
            {"file_id": 2, "folder": "HR", "name": "Plan_v2.pdf", "text": second}]
    assert twins.differs("What does the plan say?", answer, second, *sent, sent) is expected


def test_two_tables_send_only_the_named_rows():
    row = "Name Role Extension\nVikram Shah Finance {}\nMeera Iyer HR {}\nRohan Mehta Planner {}"
    sent = [{"file_id": 1, "folder": "HR", "name": "Phones.pdf", "text": row.format(511, 512, 513)},
            {"file_id": 2, "folder": "HR", "name": "Phones_v2.pdf", "text": row.format(611, 612, 613)}]
    text = " ".join(hit["text"] for hit in answers.prompt_hits("What is Vikram Shah's extension?", sent))
    assert "511" in text and "611" in text and not any(n in text for n in ("512", "513", "612", "613"))
    assert answers.prompt_hits("Who is in HR?", sent) == sent
