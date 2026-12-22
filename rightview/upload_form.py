import ntpath
import re
from contextlib import aclosing, asynccontextmanager
from unicodedata import category

from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect


CHUNK_SIZE = 64 * 1024
FORM_CONTROL = re.compile(r"%(?:[01][0-9a-f]|7f)", re.IGNORECASE)


def validate_folder(folder):
    for part in folder.split("/"):
        validate_name(part)


# Blank-looking letters and symbols that are not format characters or spaces by category.
INVISIBLE = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u2800\u3164\uffa0")
INVISIBLE_DETAIL = "Folder and file names cannot contain invisible characters or special spaces."


def _invisible(char):
    kind = category(char)
    return kind in ("Cf", "Zl", "Zp") or (kind == "Zs" and char != " ") or char in INVISIBLE


def validate_name(name):
    # Zero-width, direction and other format characters, and spaces other than the plain space,
    # would let a name look exactly like another one ("HR\u200b" next to "HR").
    if isinstance(name, str) and any(_invisible(char) for char in name):
        raise HTTPException(422, INVISIBLE_DETAIL)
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
