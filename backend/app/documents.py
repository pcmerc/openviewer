"""Files readers attach to a study: what types are accepted and how they are named.

The type comes from the file's content, never from the browser's claim or the
file name, and downloads are always sent as attachments with that type, so an
upload can't be served back as a web page.
"""

from __future__ import annotations

import io
import os
import re
import unicodedata
import zipfile
from urllib.parse import quote

# content type -> file extensions it may have (the first is added when missing)
TYPES = {
    "application/pdf": (".pdf",),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (".docx",),
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "text/plain": (".txt",),
}
MAX_ZIP_ENTRIES = 5000
ACCEPTED = "PDF, Word (.docx), PNG, JPEG or plain text"


def sniff(data: bytes) -> str | None:
    """The content type of an accepted file, or None."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"PK\x03\x04"):
        if data.count(b"PK\x01\x02") > MAX_ZIP_ENTRIES:  # directory entries; a document has a few dozen
            return None
        try:  # only reads the directory: nothing is extracted
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
        except (zipfile.BadZipFile, ValueError, OSError):
            return None
        if "word/document.xml" in names and "[Content_Types].xml" in names:
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return None
    if data and b"\x00" not in data:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return "text/plain"
    return None


def clean_filename(raw: str, content_type: str) -> str:
    """A safe display and download name: no path, no control characters, the right extension."""
    name = unicodedata.normalize("NFC", raw or "")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r"\s+", " ", name).strip(" .")
    stem, ext = os.path.splitext(name)
    if ext.lower() not in TYPES[content_type]:  # e.g. "report" or "scan.pdf" that is really a PNG
        stem, ext = name, TYPES[content_type][0]
    stem = stem[: 200 - len(ext)].rstrip(" .") or "document"
    return stem + ext


def content_disposition(filename: str) -> str:
    """``attachment`` with an ASCII fallback and the UTF-8 name (RFC 6266 / 5987)."""
    ascii_name = unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode()
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", ascii_name)
    ascii_name = re.sub(r" +", " ", ascii_name).strip() or "document"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
