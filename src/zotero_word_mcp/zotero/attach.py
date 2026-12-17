"""Attaching files to items, from a path on this computer or a URL."""

from __future__ import annotations

import mimetypes
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from .client import ZoteroClient
from .write import NOT_EDITABLE_TYPES, _with_write_key

# ----------------------------------------------------------------------
# file attachments
#
# The local API accepts file uploads in the same three steps as the web API:
# create the attachment item, ask for upload authorisation, then post the bytes
# to the URL Zotero returns, which here is Zotero itself. pyzotero runs those
# steps, but its attachment_simple helper fetches a template from /items/new,
# which the local API does not have, so the attachment item is built here.
#
# A URL is downloaded by this server, which runs on the person's machine and
# can reach the internet. Publishers often answer a PDF link with an HTML
# landing page or a login wall, so the bytes are checked before anything is
# written.

PDF_MAGIC = b"%PDF-"
DOWNLOAD_HEADERS = {
    # Some publishers refuse requests with no browser-like User-Agent.
    "User-Agent": "Mozilla/5.0 (Macintosh) zotero-word-mcp",
    "Accept": "application/pdf,application/octet-stream;q=0.9,*/*;q=0.5",
}


# Large enough for any paper or thesis, small enough that a wrong link to a
# video or a dataset fails quickly instead of filling memory.
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024

# File types worth attaching to a reference. Anything else, and anything in a
# hidden file or folder such as ~/.ssh, is refused: text read from a PDF could
# otherwise talk a model into attaching a key file, which then syncs to
# zotero.org with the library.
ATTACHABLE_SUFFIXES = {
    ".pdf",
    ".epub",
    ".djvu",
    ".doc",
    ".docx",
    ".odt",
    ".rtf",
    ".txt",
    ".md",
    ".html",
    ".htm",
    ".xml",
    ".tex",
    ".bib",
    ".ris",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".tif",
    ".tiff",
    ".svg",
    ".webp",
    ".csv",
    ".tsv",
    ".xls",
    ".xlsx",
    ".ods",
    ".ppt",
    ".pptx",
    ".odp",
    ".mp3",
    ".wav",
    ".flac",
    ".mp4",
    ".mov",
    ".zip",
}


class DownloadFailed(RuntimeError):
    """A URL did not give a file that can be attached."""


def _safe_filename(name: str) -> str:
    name = re.sub(r"[^\w.\- ]+", "_", name).strip(" ._")
    return name[:120]


def download_filename(url: str, content_disposition: str | None, body: bytes) -> str:
    """Choose a file name for a download, so Zotero shows a sensible one."""
    name = ""
    if content_disposition:
        match = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", content_disposition, re.I)
        if match:
            name = unquote(match.group(1))
    if not name:
        name = unquote(Path(urlparse(url).path).name)
    name = _safe_filename(name) or "download"
    if body.startswith(PDF_MAGIC) and not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def check_download(url: str, content_type: str, body: bytes) -> None:
    """Refuse a web page that came back in place of the file."""
    if not body:
        raise DownloadFailed(f"{url} returned an empty response.")
    if body.startswith(PDF_MAGIC):
        return
    head = body[:512].lstrip().lower()
    if "html" in content_type.lower() or head.startswith((b"<!doctype html", b"<html")):
        raise DownloadFailed(
            f"{url} returned a web page, not a file. The publisher may want a login or "
            "show a landing page first. Find a direct PDF link, or download the file "
            "and give its path instead."
        )


def download(url: str, dest_dir: Path, http: httpx.Client | None = None) -> Path:
    """Download a URL into a directory and return the saved file."""
    own = http is None
    http = http or httpx.Client(follow_redirects=True, timeout=60.0, headers=DOWNLOAD_HEADERS)
    try:
        with http.stream("GET", url) as response:
            if response.status_code >= 400:
                raise DownloadFailed(f"{url} answered HTTP {response.status_code}.")
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise DownloadFailed(
                        f"{url} is larger than {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB, so it was not attached."
                    )
                chunks.append(chunk)
            body = b"".join(chunks)
    except httpx.HTTPError as exc:
        raise DownloadFailed(f"Could not download {url}: {exc}") from exc
    finally:
        if own:
            http.close()

    check_download(url, response.headers.get("content-type", ""), body)
    path = dest_dir / download_filename(str(response.url), response.headers.get("content-disposition"), body)
    path.write_bytes(body)
    return path


def check_local_file(source: str) -> Path:
    """A local file that may be attached, or an error saying why not."""
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"No file at {path}.")
    if any(part.startswith(".") for part in path.parts):
        raise PermissionError(f"{path} is in a hidden file or folder, so it is not attached.")
    if path.suffix.lower() not in ATTACHABLE_SUFFIXES:
        raise PermissionError(
            f"{path.name} is not a document, image, data or media file, so it is not attached."
        )
    return path


def attachment_payload(path: Path, title: str | None) -> dict[str, Any]:
    """The attachment item for a stored file, as pyzotero's uploader expects it."""
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.read_bytes()[:5] == PDF_MAGIC:
        content_type = "application/pdf"
    return {
        "itemType": "attachment",
        "linkMode": "imported_file",
        "title": title or ("Full Text PDF" if content_type == "application/pdf" else path.name),
        "filename": str(path),
        "contentType": content_type,
        "tags": [],
        "relations": {},
    }


def attach_file(
    client: ZoteroClient,
    key: str,
    source: str,
    title: str | None = None,
    library: str | None = None,
) -> dict[str, Any]:
    """Attach a file to an item, from a path on this machine or a URL."""
    lib = client.library(library)
    client.require_write_access(lib)

    parent = client.get_json(f"{lib.prefix}/items/{key}")["data"]
    if parent.get("itemType") in NOT_EDITABLE_TYPES:
        raise ValueError(f"{key} is a {parent['itemType']}. Attach the file to the paper it belongs to.")

    with tempfile.TemporaryDirectory(prefix="zotero-word-mcp-") as tmp:
        if re.match(r"https?://", source.strip(), re.I):
            path = download(source.strip(), Path(tmp))
        else:
            path = check_local_file(source)
        size = path.stat().st_size

        # The uploader adds the new key to the payload it is given, so a retry
        # after authorising needs a fresh one or it skips creating the item.
        result = _with_write_key(
            client,
            lib,
            lambda api: api.upload_attachments([attachment_payload(path, title)], parentid=key),
        )

    done = (result.get("success") or []) + (result.get("unchanged") or [])
    if not done:
        reasons = [str(f.get("error", "unknown reason")) for f in result.get("failure") or []]
        raise RuntimeError(f"Zotero did not store the file: {'; '.join(reasons) or result}")

    item = done[0]
    return {
        "attached": True,
        "library": lib.key,
        "parent": key,
        "key": item.get("key", ""),
        "title": item.get("title", ""),
        "filename": path.name,
        "contentType": item.get("contentType", ""),
        "bytes": size,
    }
