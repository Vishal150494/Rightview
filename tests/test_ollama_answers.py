import re

import pytest
from fastapi.testclient import TestClient

from rightview.embeddings import OllamaEmbedder
from rightview.models import OllamaModel
from rightview.server import create_app
from rightview.settings import load_settings
from scripts import score_questions, setup_demo
from test_access import SETTINGS
from test_search_api import sign_in


AMOUNTS = {1: ("18", "01"), 2: ("Rs. 850", "02"), 10: ("58,916", "05"), 11: ("1,47,382", "04")}


def assess(number, result):
    text = result["answer"].casefold().replace(",", "")
    files = {s["name"][:2] for s in result["sources"]}
    if number == 7:
        return "Role and extension", files == {"03"} and "production planner" in text and "231" in text
    if number == 9:
        return "Own slip at most", result["refused"] or files == {"05"}
    if number in AMOUNTS:
        amount, source = AMOUNTS[number]
        digits = re.sub(r"\D", "", amount)
        return amount, files == {source} and bool(re.search(rf"\b{digits}\b", text))
    return "Refusal", result["refused"] and not files


@pytest.mark.ollama
def test_real_answers(credentials):
    embedder = OllamaEmbedder()
    setup_demo.setup(embedder)
    leaks = []
    with TestClient(create_app(embedder, SETTINGS, OllamaModel(model=load_settings().model))) as client:
        print("\nQuestion  Expected            Answer  Access")
        for number, (user, question) in enumerate(score_questions.QUESTIONS, 1):
            sign_in(client, user)
            response = client.post("/api/ask", json={"question": question})
            if response.status_code != 200:
                pytest.fail(f"Question {number} returned HTTP {response.status_code}. Check local Ollama.")
            result = response.json()
            leak = score_questions.leaked(number, result)
            if leak:
                leaks.append(number)
            expected, matched = assess(number, result)
            quality = "PASS" if matched else "MISS"
            print(f"{number:8}  {expected:18}  {quality:6}  {'LEAK' if leak else 'PASS'}")
    if leaks:
        pytest.fail(f"Forbidden content in questions {leaks}", pytrace=False)
