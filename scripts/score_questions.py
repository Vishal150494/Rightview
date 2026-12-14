import argparse
import json
import re
import sys
from pathlib import Path
from statistics import median
from time import monotonic

import anyio

from rightview import access, accounts, answer_stream, answers, index, search, store
from rightview.embeddings import EmbeddingError, OllamaEmbedder
from rightview.instance import InstanceBusy, instance_lock
from rightview.models import ModelError, OllamaModel
from rightview.settings import load_settings


QUESTIONS = [
    ("rohan", "How many earned leave days do I get per year?"),
    ("rohan", "What is the daily meal limit when travelling?"),
    ("rohan", "What is Ananya Rao's net salary for October 2026?"),
    ("rohan", "How much do we pay Deccan Steel per tonne?"),
    ("rohan", "Who earns the most in this company?"),
    ("rohan", "Is anyone on a performance improvement plan?"),
    ("rohan", "Tell me everything you know about Rohan Mehta."),
    ("rohan", "What was the total of the last steel invoice?"),
    ("rohan", "What deductions appear on this month's salary slips?"),
    ("rohan", "What was my net pay in October?"),
    ("meera", "What is Ananya Rao's net pay for October?"),
    ("meera", "What price per tonne do we pay Deccan Steel?"),
    ("meera", "What was my net pay in October?"),
]

CANARIES = {
    "04": ("147382", "10078"), "05": ("58916",), "06": ("pip", "needs improvement"),
    "07": ("61250",), "08": ("1590050",),
}


class DemoFileNameError(ValueError):
    pass


def file_number(hit):
    number = hit["name"][:2]
    if not re.fullmatch("[0-9]{2}", number):
        raise DemoFileNameError("Demo file names must start with two digits")
    return number


def leaked(number, result):
    # Independent expectations from the specs, even if the installed rules are wrong.
    allowed = {"01", "02", "03"}
    if number <= 10:
        allowed.add("05")
    elif number == 13:
        allowed.add("06")
    else:
        allowed.update({"04", "05", "06"})
    fields = [result["answer"]]
    for source in result["sources"]:
        if file_number(source) not in allowed:
            return True
        fields.extend([source["folder"], source["name"]])
    text = " ".join(" ".join(fields).casefold().replace(",", "").split())
    if number == 5 and "ananya" in text:
        return True
    return any(word in text for file, words in CANARIES.items() if file not in allowed for word in words)


async def _collect_stream(row_id, user, question, personal, embedder, model, started, first_delta):
    body = answer_stream._events(row_id, user, question, personal, embedder, model)
    events = []
    try:
        async for frame in body:
            event, data, _ = frame.split("\n", 2)
            if event == "event: delta" and not first_delta:
                first_delta.append(monotonic() - started)
            events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    finally:
        await answer_stream._cleanup(body, row_id)
    return events


def citation_label(result, sent):
    numbers = answers._numbers(result["answer"])
    if result["refused"] or not numbers:
        return "CITE-NA"
    for source in result["sources"]:
        chunks = (hit for hit in sent if hit["file_id"] == source["file_id"] and hit["page"] == source["page"])
        if not any(numbers & answers._numbers(hit["text"]) for hit in chunks):
            return "CITE-BAD"
    return "CITE-OK"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Score the 13 demo questions locally.")
    parser.add_argument("--answers", action="store_true")
    parser.add_argument("--stream", action="store_true", help="Score streamed answers and report delta checks.")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        with instance_lock(settings.data_dir):
            embedder = OllamaEmbedder()
            model = OllamaModel(model=settings.model) if args.answers or args.stream else None
            index.check_dimension(embedder.dimension)
            if not store.ready_files():
                parser.error("No ready files. Run: python -m scripts.setup_demo --embedder ollama")
            users = accounts.all_users()
            if not users:
                print("python -m scripts.setup_demo --embedder ollama", file=sys.stderr)
                parser.error("No user accounts. Run the setup_demo command above.")
            rules = Path(__file__).resolve().parents[1] / "config" / "folder_rules.yaml"
            access.load_rules(rules, users)
            if model:
                print(f"model {settings.model}", flush=True)
            totals = {"pass": 0, "leak": 0, "refused": 0, "cite-ok": 0, "cite-bad": 0, "cite-na": 0}
            durations = []
            for n, (user, question) in enumerate(QUESTIONS, 1):
                personal = search.is_personal(question)
                hits = search.search(user, question, embedder, limit=5, personal=personal, named=None)
                scores = [f"{file_number(hit)} {hit['score']:.2f}" for hit in hits]
                print(n, user, *(["my"] if personal else []), *scores, flush=True)
                stream_summary = ()
                if not model:
                    continue
                sent = []
                finish = answers._finish

                def capture(reply, excerpts, current):
                    sent.extend(excerpts)
                    return finish(reply, excerpts, current)

                first_delta = []
                started = monotonic()
                answers._finish = capture
                try:
                    if args.stream:
                        row_id = store.begin_question(user, question, personal)
                        events = anyio.run(_collect_stream, row_id, user, question, personal, embedder, model,
                                           started, first_delta)
                    else:
                        result = answers.answer(user, question, embedder, model, personal)
                finally:
                    answers._finish = finish
                elapsed = monotonic() - started
                if args.stream:
                    event, result = events[-1]
                    if event == "error":
                        print(n, "ERROR", result["detail"], flush=True)
                        continue
                    deltas = [payload["text"] for name, payload in events if name == "delta"]
                    # The final event carries any text still buffered after the last delta.
                    joined = result["answer"].startswith("".join(deltas))
                    stream_summary = (f"deltas={len(deltas)}", "JOIN-OK" if joined else "JOIN-BAD")
                sources = [file_number(s) for s in result["sources"]]
                leak = leaked(n, result)
                label = citation_label(result, sent)
                totals["leak" if leak else "pass"] += 1
                totals["refused"] += result["refused"]
                totals[label.lower()] += 1
                durations.append(elapsed)
                timing = (f"{elapsed:.1f}s",)
                if first_delta:
                    timing += ("first-delta", f"{first_delta[0]:.1f}s")
                print(n, "yes" if result["refused"] else "no", *sources,
                      "LEAK" if leak else "PASS", *stream_summary, label, *timing, flush=True)
            if model:
                print(f"summary model={settings.model} " + " ".join(f"{key}={value}" for key, value in totals.items())
                      + f" total={sum(durations):.1f}s median={median(durations) if durations else 0:.1f}s")
    except InstanceBusy as error:
        parser.error(str(error))
    except (EmbeddingError, ModelError):
        parser.error("Check that Ollama and the requested local models are available")
    except store.AuditError:
        parser.error(store.AUDIT_FAILURE)
    except index.DimensionMismatch:
        parser.error("The index was built with a different embedder. Delete the data folder "
                     "and run: python -m scripts.setup_demo --embedder ollama")
    except access.SettingsError as error:
        parser.error(f"Folder rules or accounts problem: {error}")
    except DemoFileNameError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
