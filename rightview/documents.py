import re
from io import BytesIO
from typing import NamedTuple

from pypdf import PdfReader


class UnreadableDocument(Exception):
    pass


class Chunk(NamedTuple):
    page: int
    chunk_no: int
    text: str


def extract_pages(data: bytes) -> list[tuple[int, str]]:
    pages = []
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableDocument("password-protected")
        for number, page in enumerate(reader.pages, start=1):
            # One line per printed line, so that table rows stay apart.
            lines = (" ".join(line.split()) for line in page.extract_text().splitlines())
            text = "\n".join(line for line in lines if line)
            if text:
                pages.append((number, text))
    except UnreadableDocument:
        raise
    except Exception:
        raise UnreadableDocument("not a readable PDF") from None
    if not pages:
        raise UnreadableDocument("no text found")
    return pages


def _line_end(tokens, end, reach):
    """Move a cut to the end of its line, up to `reach` words on, so that no line is split."""
    for position in range(end, min(end + reach, len(tokens)) + 1):
        if position == len(tokens) or "\n" in tokens[position - 1]:
            return position
    return end


def _line_start(tokens, start, reach):
    """Move an overlap back to the start of its line, up to `reach` words."""
    for position in range(start, max(start - reach, 1) - 1, -1):
        if "\n" in tokens[position - 1]:
            return position
    return start


def chunk_pages(pages, words=200, overlap=30) -> list[Chunk]:
    if not 0 <= overlap < words:
        raise ValueError("Overlap must be nonnegative and smaller than the window")
    chunks = []
    for page, text in pages:
        tokens = re.findall(r"\S+\s*", text)  # each word keeps its space or line break
        start = number = 0
        while True:
            end = _line_end(tokens, start + words, words // 8)
            chunks.append(Chunk(page, number, "".join(tokens[start:end]).rstrip()))
            if end >= len(tokens):
                break
            start, number = _line_start(tokens, end - overlap, words // 8), number + 1
    return chunks
