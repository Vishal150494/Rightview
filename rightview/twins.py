"""Two versions of one document that give different values (acceptance test B1).

Two files are versions of one document when their names match once numbering, copy marks and words such
as "corrected" are removed: 11_Hiring_Plan_Q1_2027.pdf and Hiring_Plan_Q1_2027.pdf. Dates and people's
names stay in, so October's and November's payslips are never versions of each other.
"""

import re


VERSION_WORDS = {"copy", "corrected", "correction", "draft", "final", "latest", "new", "old", "revised",
                 "revision", "rev", "updated", "update", "version", "ver"}
VALUE = re.compile(r"[^\W_]+(?:[-/][^\W_]+)*")


def document_key(name):
    stem = re.sub(r"\.pdf$", "", name.casefold())
    words = re.findall(r"[^\W_]+", stem)
    if len(words) > 1 and re.fullmatch(r"\d{1,3}", words[0]):
        words = words[1:]  # list numbering: 11_Hiring_Plan
    if len(words) > 1 and re.fullmatch(r"\d", words[-1]) and re.search(r"[ _(-]\d\)?$", stem):
        words = words[:-1]  # copy mark: Hiring_Plan (1)
    kept = [word for word in words if word not in VERSION_WORDS and not re.fullmatch(r"v\d{1,2}", word)]
    return tuple(kept)


def is_twin(first, second):
    key = document_key(first["name"])
    return first["file_id"] != second["file_id"] and bool(key) and key == document_key(second["name"])


def _plain(text):
    return re.sub(r"(?<=\d),(?=\d)", "", text)


def _values(question, answer, own, other):
    """Figures, codes and names in the answer that its own file has and the other file does not."""
    asked = {word.casefold() for word in VALUE.findall(_plain(question))}
    own, other = ({word.casefold() for word in VALUE.findall(_plain(text))} for text in (own, other))
    return {word for word in VALUE.findall(_plain(answer))
            if (word[0].isupper() or any(c.isdigit() for c in word))
            and word.casefold() in own - other - asked}


def _text(file_id, sent):
    return "\n".join(hit["text"] for hit in sent if hit["file_id"] == file_id)


def other_version(question, answer, sent):
    """(file the answer's value comes from, its other version), or None when there is nothing to check."""
    for first in sent:
        for second in sent:
            if not is_twin(first, second):
                continue
            mine, theirs = _text(first["file_id"], sent), _text(second["file_id"], sent)
            if _values(question, answer, mine, theirs) and not _values(question, answer, theirs, mine):
                return first, second
    return None


def differs(question, second_answer, first, second, sent):
    """The second answer holds a value that only the second file has."""
    return bool(_values(question, second_answer, _text(second["file_id"], sent), _text(first["file_id"], sent)))


def combined(answer, second_answer, first, second):
    names = [first["name"], second["name"]]
    if names[0] == names[1]:
        names = [f"{hit['folder']}/{hit['name']}" for hit in (first, second)]
    return ("These two files disagree. Ask the person responsible for them which one is correct.\n"
            f"- {names[0]}: {answer.strip()}\n- {names[1]}: {second_answer.strip()}")
