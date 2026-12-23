"""Two versions of one document that give different values (acceptance test B1).

Two files are versions of one document when their names match once list numbering, a "(1)" copy mark and
words such as "corrected" are removed: 11_Hiring_Plan_Q1_2027.pdf and Hiring_Plan_Q1_2027.pdf. Dates, other
numbers and people's names stay in. Files in different people's payslip folders are never versions of each
other. Under one main folder they must share a folder or sit in one below the other; across main folders the
shared name must be long enough to be telling.
"""

import re
from difflib import SequenceMatcher

from . import access


VERSION_WORDS = {"copy", "corrected", "correction", "draft", "final", "latest", "revised", "revision", "rev",
                 "updated", "update", "version", "ver"}
TELLING_WORDS = 4
VALUE = re.compile(r"[^\W_]+(?:[-/][^\W_]+)*")


def document_key(name):
    """(list number or None, the words that identify the document)."""
    stem = re.sub(r"\.pdf$", "", name.casefold())
    stem = re.sub(r"[ _]*\(\d{1,2}\)$", "", stem)
    number = re.match(r"(\d{1,2})[ _.-]+(?=[^\W\d_])", stem)  # 11_Hiring, but not 01-10-2026_Minutes
    if number:
        stem = stem[number.end():]
    words = tuple(word for word in re.findall(r"[^\W_]+", stem)
                  if word not in VERSION_WORDS and not re.fullmatch(r"v\d{1,2}", word))
    return number and number[1], words


def is_twin(first, second):
    if first["file_id"] == second["file_id"]:
        return False
    (one, words), (two, others) = document_key(first["name"]), document_key(second["name"])
    if not words or words != others or (one and two and one != two):
        return False
    folders = first["folder"], second["folder"]
    if len({access.personal_owner(folder + "/x") for folder in folders}) > 1:
        return False
    near = any(a == b or b.startswith(a + "/") for a, b in (folders, folders[::-1]))
    # Pune/Report.pdf and Nashik/Report.pdf under one main folder are two reports, not two versions.
    return near or (folders[0].split("/")[0] != folders[1].split("/")[0] and len(words) >= TELLING_WORDS)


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


def _figures(question, answer, text):
    """Figures and codes in the answer that its file has. Years and quarters are context, not values."""
    asked, own = (set(VALUE.findall(_plain(part).casefold())) for part in (question, text))
    return {word for word in VALUE.findall(_plain(answer).casefold())
            if any(c.isdigit() for c in word) and word in own - asked
            and not re.fullmatch(r"(?:19|20)\d\d|q[1-4]", word)}


def _swapped(answer, second_answer, own, other):
    """The answers read alike except that one value stands where the other file's value does."""
    first, second = (VALUE.findall(_plain(text).casefold()) for text in (answer, second_answer))
    return any(tag == "replace" and set(first[a:b]) <= own and set(second[c:d]) <= other
               for tag, a, b, c, d in SequenceMatcher(None, first, second, autojunk=False).get_opcodes())


def differs(question, answer, second_answer, first, second, sent):
    """Each answer holds a value that only its own file has. Figures decide when both answers have them."""
    mine, theirs = _text(first["file_id"], sent), _text(second["file_id"], sent)
    own = {word.casefold() for word in _values(question, answer, mine, theirs)}
    other = {word.casefold() for word in _values(question, second_answer, theirs, mine)}
    figures, other_figures = _figures(question, answer, mine), _figures(question, second_answer, theirs)
    if figures and other_figures:
        return bool(own & figures and other & other_figures) or _swapped(answer, second_answer, own, other)
    return bool(own and other)


def combined(answer, second_answer, first, second):
    names = [first["name"], second["name"]]
    if names[0] == names[1]:
        names = [f"{hit['folder']}/{hit['name']}" for hit in (first, second)]
    return ("These two files disagree. Ask the person responsible for them which one is correct.\n"
            f"- {names[0]}: {answer.strip()}\n- {names[1]}: {second_answer.strip()}")
