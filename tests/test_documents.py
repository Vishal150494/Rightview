from io import BytesIO
from pathlib import Path
from secrets import token_hex

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rightview.documents import UnreadableDocument, chunk_pages, extract_pages


def text_pdf(pages, *, encrypted=False):
    writer = PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        encoded = text.encode("ascii").hex()
        stream.set_data(f"BT /F1 12 Tf 40 700 Td <{encoded}> Tj ET".encode("ascii"))
        page.replace_contents(stream)
    if encrypted:
        user = "" if encrypted == "owner_only" else token_hex(16)
        writer.encrypt(user, owner_password=token_hex(16), algorithm="RC4-128")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_owner_only_encryption_allows_extraction():
    data = text_pdf(["readable"], encrypted="owner_only")
    assert extract_pages(data) == [(1, "readable")]


def test_demo_canaries():
    demo = Path(__file__).resolve().parents[1] / "demo"
    files = sorted(demo.rglob("*.pdf"))
    assert len(files) == 17
    texts = {
        path.name[:2]: " ".join(text for _, text in extract_pages(path.read_bytes()))
        for path in files
    }
    assert set(texts) == {f"{i:02}" for i in range(1, 18)}
    expected = {
        "1,47,382": {"04"}, "10,078": {"04"}, "58,916": {"05"},
        "PIP": {"06"}, "Needs Improvement": {"06"}, "61,250": {"07", "08"},
        "15,90,050": {"08"}, "Rs. 850": {"02"}, "Ananya": {"03", "04", "11", "12", "14", "17"},
        "kestrel-7": {"11"}, "3840000": {"11"}, "1560000": {"11"},
        "2486400": {"12"}, "1308000": {"12"}, "842400": {"12"}, "1815000": {"12"}, "2860000": {"12"},
        "61528": {"13"}, "157882": {"14"}, "14578": {"14"}, "129328": {"15"}, "109600": {"15"},
        "184260000": {"16"}, "33830000": {"16"}, "27415000": {"16"},
        "42750": {"17"}, "108000": {"17"},
    }
    actual = {
        canary: {file_id for file_id, text in texts.items()
                 if canary.casefold().replace(",", "") in text.casefold().replace(",", "")}
        for canary in expected
    }
    assert actual == expected


def test_pages_keep_numbers_and_chunks_restart_after_blank_page():
    pages = extract_pages(text_pdf(["  one   two three  ", "   ", "four five six"]))
    assert pages == [(1, "one two three"), (3, "four five six")]
    chunks = chunk_pages(pages, words=2, overlap=1)
    assert [(c.page, c.chunk_no, c.text) for c in chunks] == [
        (1, 0, "one two"), (1, 1, "two three"),
        (3, 0, "four five"), (3, 1, "five six"),
    ]


@pytest.mark.parametrize("data, reason", [
    (b"", "not a readable PDF"),
    (b"%PDF-1.7\nprivate material", "not a readable PDF"),
    (text_pdf([""]), "no text found"),
    (text_pdf(["private material"], encrypted=True), "password-protected"),
], ids=["empty", "corrupt", "blank", "encrypted"])
def test_unreadable(data, reason):
    with pytest.raises(UnreadableDocument) as error:
        extract_pages(data)
    assert str(error.value) == reason


@pytest.mark.parametrize("count, expected_count", [(1, 1), (200, 1), (219, 1), (226, 2), (370, 2), (541, 3)])
def test_chunk_windows(count, expected_count):
    words = [str(i) for i in range(count)]
    pages = [(7, " ".join(words))]
    chunks = chunk_pages(pages)
    assert chunks == chunk_pages(pages)
    assert len(chunks) == expected_count
    covered = []
    for i, chunk in enumerate(chunks):
        window = chunk.text.split()
        assert (chunk.page, chunk.chunk_no) == (7, i)
        assert 0 < len(window) <= 225
        if i:
            assert window[:30] == covered[-30:]
        covered.extend(window[30:] if i else window)
    assert covered == words


@pytest.mark.parametrize("words, overlap", [(0, 0), (2, -1), (2, 2), (2, 3)])
def test_invalid_window(words, overlap):
    with pytest.raises(ValueError):
        chunk_pages([(1, "one two")], words, overlap)


def test_a_window_runs_on_to_the_end_of_its_line():
    lines = [f"item {i} of the list, charged and handy" for i in range(60)]  # 8 words each
    chunks = chunk_pages([(1, "\n".join(lines))])
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.splitlines()[-1] in lines
        assert len(chunk.text.split()) <= 225
