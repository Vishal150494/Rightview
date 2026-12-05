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
            text = " ".join(page.extract_text().split())
            if text:
                pages.append((number, text))
    except UnreadableDocument:
        raise
    except Exception:
        raise UnreadableDocument("not a readable PDF") from None
    if not pages:
        raise UnreadableDocument("no text found")
    return pages


def chunk_pages(pages, words=200, overlap=30) -> list[Chunk]:
    if not 0 <= overlap < words:
        raise ValueError("Overlap must be nonnegative and smaller than the window")
    chunks = []
    for page, text in pages:
        tokens = text.split()
        for number, start in enumerate(range(0, len(tokens), words - overlap)):
            end = start + words
            chunks.append(Chunk(page, number, " ".join(tokens[start:end])))
            if end >= len(tokens):
                break
    return chunks
