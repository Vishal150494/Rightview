"""Catch a value copied from a neighbouring table row (acceptance test B4).

Narrow on purpose. It acts only when the question names one person, exactly one table row starts with
that name, and the answer's only number is the last-column value of another row instead.
"""

import re


NAME = re.compile(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b")
ROW = re.compile(r"^[A-Z][a-z]+ [A-Z][a-z]+ .*?(\d[\d,]*)$")
QUESTION_WORDS = {"Are", "Can", "Did", "Do", "Does", "Has", "How", "Is", "The", "Was", "What", "When",
                  "Where", "Which", "Who", "Will"}
MIN_OTHER_ROWS = 2


def _names(question):
    found = set()
    for match in NAME.findall(question):
        words = match.split()
        while words and words[0] in QUESTION_WORDS:
            words.pop(0)
        if len(words) > 1:
            found.add(" ".join(words))
    return found


def _value(row):
    match = ROW.match(row)
    return match.group(1).replace(",", "") if match else None


def _table(question, hits):
    """(named row, values of the other rows in its table), or None when the check does not apply."""
    names = _names(question)
    if len(names) != 1:
        return None
    name = names.pop()
    named, others = set(), set()
    for hit in hits:
        rows = [line for line in hit["text"].splitlines() if ROW.match(line)]
        mine = [line for line in rows if line.startswith(name + " ")]
        if mine and len(rows) - len(mine) >= MIN_OTHER_ROWS:
            named.update(mine)
            others.update(_value(line) for line in rows if line not in mine)
    return (named.pop(), others) if len(named) == 1 else None


def wrong_row(question, answer, hits):
    table = _table(question, hits)
    if table is None:
        return False
    row, others = table
    numbers = {run.replace(",", "") for run in re.findall(r"\d+(?:,\d+)*", answer)}
    return len(numbers) == 1 and numbers <= others - {_value(row)} and not numbers <= set(
        run.replace(",", "") for run in re.findall(r"\d+(?:,\d+)*", row))


def narrowed_to_named_row(question, hits):
    """The same excerpts without the other people's rows."""
    row, _ = _table(question, hits)
    return [{**hit, "text": "\n".join(line for line in hit["text"].splitlines()
                                      if line == row or not ROW.match(line))} for hit in hits]
