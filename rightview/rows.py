"""Catch a value copied from a neighbouring table row (acceptance test B4).

Narrow on purpose. It acts only when the question asks for one person's value in a table's last column,
by the column's heading ("Vikram Shah's extension", "the extension of Vikram"), and the answer holds
another row's value instead of that person's.
"""

import re


ROW = re.compile(r"^([A-Z][a-z]+) ([A-Z][a-z]+) .*?(\d[\d,]*)$")
NUMBER = re.compile(r"\d+(?:,\d+)*")
# Words that may stand between the name and the heading: "Vikram Shah's office extension".
FILLERS = r"(?:(?:current|desk|internal|office|phone|telephone) )?"


def _numbers(text):
    return {run.replace(",", "") for run in NUMBER.findall(text)}


def _tables(text):
    """(heading of the last column, rows) for each run of table rows under a heading line."""
    heading, rows = None, []
    for line in text.splitlines():
        if ROW.match(line):
            rows.append(line)
            continue
        if heading and rows:
            yield heading, rows
        words = line.split()
        heading, rows = words[-1].casefold() if words and words[-1].isalpha() else None, []
    if heading and rows:
        yield heading, rows


def _asks_for(question, name, heading):
    name, heading = re.escape(name), re.escape(heading)
    return bool(re.search(rf"\b{name}(?:['’]s?)? {FILLERS}{heading}\b", question)
                or re.search(rf"\b{heading}(?: number)? (?:of|for) {name}\b(?!['’]| [a-z]+['’])", question))


def _find(question, hits):
    """(named row, values of the other rows), or None when the check does not apply."""
    question = " ".join(question.casefold().split())
    named, others = set(), set()
    for hit in hits:
        for heading, rows in _tables(hit["text"]):
            matches = [ROW.match(line) for line in rows]
            firsts = [match[1].casefold() for match in matches]
            mine = set()
            # A question that also names someone else is a comparison: leave it alone.
            mentioned = sum(bool(re.search(rf"\b{re.escape(first)}\b", question)) for first in set(firsts))
            for line, match in zip(rows, matches):
                first, last = match[1].casefold(), match[2].casefold()
                # A first name alone counts only when it names one row of the table.
                names = [f"{first} {last}"] + ([first] if firsts.count(first) == 1 else [])
                if any(_asks_for(question, name, heading) for name in names):
                    mine.add(line)
            if len(mine) == 1 and mentioned == 1:
                named |= mine
                others |= {match[3].replace(",", "") for line, match in zip(rows, matches) if line not in mine}
    return (named.pop(), others) if len(named) == 1 and others else None


def applies(question, hits):
    return _find(question, hits) is not None


def wrong_row(question, answer, hits):
    found = _find(question, hits)
    if found is None:
        return False
    row, others = found
    value = ROW.match(row)[3].replace(",", "")
    numbers = _numbers(answer)
    return value not in numbers and bool(numbers & (others - _numbers(row)))


def narrowed_to_named_row(question, hits):
    """The same excerpts without the other people's rows."""
    row, _ = _find(question, hits)
    narrowed = []
    for hit in hits:
        drop = {line for _, rows in _tables(hit["text"]) if row in rows for line in rows if line != row}
        narrowed.append({**hit, "text": "\n".join(l for l in hit["text"].splitlines() if l not in drop)})
    return narrowed


def prompt_hits(question, hits):
    """When two files each hold a table with the named row, send only that row from each (D89)."""
    if applies(question, hits):
        return hits  # one table: wrong_row checks the reply
    narrowed = {}
    for file_id in {hit["file_id"] for hit in hits}:
        own = [hit for hit in hits if hit["file_id"] == file_id]
        if applies(question, own):
            narrowed.update((id(old), new) for old, new in zip(own, narrowed_to_named_row(question, own)))
    return [narrowed.get(id(hit), hit) for hit in hits]
