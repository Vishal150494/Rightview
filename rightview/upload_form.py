import ntpath
import re
from contextlib import aclosing, asynccontextmanager
from unicodedata import category, normalize
from unicodedata import name as unicodedata_name

from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect


CHUNK_SIZE = 64 * 1024
FORM_CONTROL = re.compile(r"%(?:[01][0-9a-f]|7f)", re.IGNORECASE)


def validate_folder(folder):
    for part in folder.split("/"):
        validate_name(part)


# Unicode Default_Ignorable_Code_Point (DerivedCoreProperties.txt, Unicode 15.1,
# https://www.unicode.org/Public/15.1.0/ucd/DerivedCoreProperties.txt): characters that render as
# nothing, such as variation selectors, Mongolian free variation selectors and Hangul fillers.
# Plus U+16FE4 (Khitan filler) and other blank-looking letters that are not in that list.
DEFAULT_IGNORABLE = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
    (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164),
    (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)
# U+2800 Braille blank, U+16FE4 Khitan filler, U+1D159 musical null notehead.
INVISIBLE = frozenset("\u2800\U00016FE4\U0001D159")
INVISIBLE_DETAIL = "Folder and file names cannot contain invisible characters or special spaces."
LOOKALIKE_DETAIL = "Folder and file names cannot mix Latin letters with Cyrillic or Greek letters."
NFC_DETAIL = "Folder and file names must use composed characters (Unicode NFC) and cannot start with a combining mark."
_CONFUSABLE_SCRIPTS = ("CYRILLIC", "GREEK")


# Top-level folders sit next to HR, Policies and Finance, so their names use an allow-list (D82):
# letters from one alphabet only, digits, spaces and a few signs. Indic combining marks (vowel signs,
# viramas) count with their own script's block.
TOP_NAME_DETAIL = ("Main folder names can use one alphabet (English letters, or one Indian script), digits, "
                   "spaces and _ - . & ( ) ,")
_TOP_NAME_SIGNS = frozenset("0123456789 _-.&(),")
_INDIC_BLOCKS = (
    ("Devanagari", 0x0900, 0x097F), ("Bengali", 0x0980, 0x09FF), ("Gurmukhi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF), ("Oriya", 0x0B00, 0x0B7F), ("Tamil", 0x0B80, 0x0BFF),
    ("Telugu", 0x0C00, 0x0C7F), ("Kannada", 0x0C80, 0x0CFF), ("Malayalam", 0x0D00, 0x0D7F),
)


def _top_name_script(char):
    """The allowed script of one character of a top-level name, "" for a digit, space or sign, None if refused."""
    if char in _TOP_NAME_SIGNS:
        return ""
    code, kind = ord(char), category(char)
    if ("A" <= char <= "Z" or "a" <= char <= "z"
            or (0xC0 <= code <= 0x17F and char not in "\u00d7\u00f7\u0130\u0131\u0138" and kind.startswith("L"))):  # dotted I, dotless i, kra
        return "Latin"
    for script, low, high in _INDIC_BLOCKS:
        if low <= code <= high and (kind.startswith("L") or kind in ("Mn", "Mc")):
            return script
    return None


def validate_top_name(name):
    # After NFKC (the form the clash check compares), every letter must come from one allowed script.
    scripts = {_top_name_script(char) for char in normalize("NFKC", name)}
    if None in scripts or len(scripts - {""}) > 1:
        raise HTTPException(422, TOP_NAME_DETAIL)


def _ignorable(code):
    return any(low <= code <= high for low, high in DEFAULT_IGNORABLE)


def _invisible(char):
    kind = category(char)
    return (kind in ("Cf", "Zl", "Zp") or (kind == "Zs" and char != " ") or char in INVISIBLE
            or _ignorable(ord(char)))


def _script(char):
    # The first word of the character name is its script for letters (LATIN, CYRILLIC, GREEK, ...).
    if not category(char).startswith("L"):
        return None
    return unicodedata_name(char, "").split(" ", 1)[0] or None


def _mixed_latin(name):
    # The ".pdf" extension is Latin in every file name, so a Cyrillic or Greek file name is judged
    # without it.
    if name.lower().endswith(".pdf"):
        name = name[:-4]
    scripts = {_script(char) for char in name} - {None}
    return "LATIN" in scripts and any(script in scripts for script in _CONFUSABLE_SCRIPTS)


def validate_name(name):
    # Zero-width, direction and other format characters, default-ignorable characters and spaces
    # other than the plain space would let a name look exactly like another one ("HR\u200b" next
    # to "HR"); so would a Cyrillic letter among Latin ones ("\u041dR") or a decomposed accent.
    if isinstance(name, str) and name:
        if any(_invisible(char) for char in name):
            raise HTTPException(422, INVISIBLE_DETAIL)
        if category(name[0]) in ("Mn", "Mc", "Me") or normalize("NFC", name) != name:
            raise HTTPException(422, NFC_DETAIL)
        if _mixed_latin(name):
            raise HTTPException(422, LOOKALIKE_DETAIL)
    if (not name or name in {".", ".."} or len(name) > 255
            or any(char in name for char in "/\\:") or ntpath.isreserved(name)
            or any(category(char) == "Cc" for char in name)):
        raise HTTPException(422, "Invalid request")


def _too_large():
    return HTTPException(413, "PDF exceeds the upload size limit")


class _BoundedMultipart(MultiPartParser):
    def __init__(self, headers, stream, limit, fields):
        super().__init__(headers, stream, max_files=1, max_fields=fields, max_part_size=CHUNK_SIZE)
        self.limit = limit
        self.file_size = 0
        self.complete = False

    def on_headers_finished(self):
        # python-multipart strips Windows paths from some filenames for legacy IE.
        if b"\\" in self._current_part.content_disposition:
            raise HTTPException(422, "Invalid request")
        super().on_headers_finished()
        if self._current_part.file is not None:
            name = self._current_part.file.filename or ""
            validate_name(name)
            # Browser multipart encoding represents certain filename controls as %XX.
            if FORM_CONTROL.search(name):
                raise HTTPException(422, "Invalid request")

    def on_part_data(self, data, start, end):
        if self._current_part.file is not None:
            self.file_size += end - start
            if self.file_size > self.limit:
                raise _too_large()
        super().on_part_data(data, start, end)

    def on_end(self):
        self.complete = True


async def _bounded_stream(request, limit):
    remaining = limit + CHUNK_SIZE  # Bound multipart headers and fields as well as PDF data.
    async with aclosing(request.stream()) as stream:
        async for body in stream:
            for start in range(0, len(body), CHUNK_SIZE):
                chunk = body[start:start + CHUNK_SIZE]
                remaining -= len(chunk)
                if remaining < 0:
                    raise _too_large()
                yield chunk


@asynccontextmanager
async def upload_form(request: Request, *, adding: bool):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise HTTPException(422, "Invalid request")
    limit = request.app.state.max_upload_bytes
    async with aclosing(_bounded_stream(request, limit)) as stream:
        parser = _BoundedMultipart(request.headers, stream, limit, 2 if adding else 0)
        try:
            form = await parser.parse()
        except (MultiPartException, ClientDisconnect):
            raise HTTPException(422, "Invalid request") from None
    try:
        fields = dict(form)
        allowed = {"file", "folder", "confirm_everyone"} if adding else {"file"}
        file = fields.get("file")
        if (not parser.complete or len(form.multi_items()) != len(fields)
                or fields.keys() - allowed or not isinstance(file, UploadFile)):
            raise HTTPException(422, "Invalid request")
        yield fields, file
    finally:
        await form.close()


async def read_pdf(file):
    name = file.filename or ""
    prefix = await file.read(5)
    if not name.lower().endswith(".pdf") or prefix != b"%PDF-":
        raise HTTPException(415, "Only PDF files are accepted")
    chunks = [prefix]
    while chunk := await file.read(CHUNK_SIZE):
        chunks.append(chunk)
    return b"".join(chunks)


def multipart_schema(*, adding: bool):
    properties = {"file": {"type": "string", "format": "binary"}}
    required = ["file"]
    if adding:
        properties.update(folder={"type": "string"}, confirm_everyone={"type": "boolean", "default": False})
        required.append("folder")
    schema = {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
    return {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": schema}}}}
