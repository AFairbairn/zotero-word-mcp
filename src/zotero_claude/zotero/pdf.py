"""Reading the text of papers, and the reader's own highlights.

Zotero indexes the text of most PDFs it stores, and that index is the cheapest
source: one request, no parsing. It is not complete, so a paper Zotero has not
indexed falls back to extracting text from the file on disk with pypdf.

Attachments are reached through ``/file/view/url``, which returns the path as
plain text. The plain ``/file`` endpoint answers with a redirect to a
``file://`` URL, which most HTTP clients refuse to follow.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from .client import Library, ZoteroClient
from .items import note_to_text, summarise

PDF = "application/pdf"


def _children(client: ZoteroClient, library: Library, key: str, item_type: str | None = None) -> list[dict]:
    """Child items of an item.

    Annotations are children of an attachment, but the endpoint leaves them out
    unless ``itemType=annotation`` is asked for explicitly, so reading someone's
    highlights needs that filter rather than a plain children request.
    """
    # A wrong key is a 404 here, and raises, rather than reading as "no notes".
    return client.get_json(f"{library.prefix}/items/{key}/children", itemType=item_type, limit=None) or []


def find_attachments(client: ZoteroClient, library: Library, key: str) -> list[dict]:
    """Attachments of an item, best readable one first."""
    attachments = [
        child for child in _children(client, library, key) if child["data"].get("itemType") == "attachment"
    ]
    attachments.sort(key=lambda a: a["data"].get("contentType") != PDF)
    return attachments


def attachment_path(client: ZoteroClient, library: Library, key: str) -> Path | None:
    """The on-disk path of an attachment, if Zotero has the file."""
    response = client.get(f"{library.prefix}/items/{key}/file/view/url")
    if response.status_code != 200:
        return None
    url = response.text.strip()
    if not url.startswith("file://"):
        return None
    # url2pathname turns file:///C:/x into C:\\x on Windows and decodes %20.
    return Path(url2pathname(urlparse(url).path))


def indexed_text(client: ZoteroClient, library: Library, key: str) -> dict[str, Any] | None:
    """Zotero's own extracted text for an attachment."""
    response = client.get(f"{library.prefix}/items/{key}/fulltext")
    if response.status_code != 200:
        return None
    payload = response.json()
    if not payload.get("content"):
        return None
    return payload


def extract_text(path: Path, first_page: int | None, last_page: int | None) -> tuple[str, int]:
    """Pull text out of a PDF with pypdf, for files Zotero has not indexed."""
    from pypdf import PdfReader

    reader = PdfReader(path)
    total = len(reader.pages)
    start = max(1, first_page or 1)
    end = min(total, last_page or total)
    pages = [reader.pages[i].extract_text() or "" for i in range(start - 1, end)]
    return "\n\n".join(pages), total


def read(
    client: ZoteroClient,
    key: str,
    library: str | None = None,
    first_page: int | None = None,
    last_page: int | None = None,
    max_characters: int = 40000,
) -> dict[str, Any]:
    """The text of a paper, from Zotero's index or the file itself."""
    lib = client.library(library)

    item = client.get_json(f"{lib.prefix}/items/{key}")
    if item["data"].get("itemType") == "attachment":
        attachment_key, parent = key, None
    else:
        attachments = find_attachments(client, lib, key)
        if not attachments:
            return {
                "key": key,
                "library": lib.key,
                "error": "This item has no attachment to read. Its abstract may still be useful.",
            }
        attachment_key = attachments[0]["key"]
        parent = summarise(lib, item)

    result: dict[str, Any] = {"key": key, "library": lib.key, "attachment": attachment_key}
    if parent:
        result["item"] = parent

    wants_pages = first_page is not None or last_page is not None
    text, source = "", ""

    if not wants_pages:
        indexed = indexed_text(client, lib, attachment_key)
        if indexed:
            text, source = indexed["content"], "zotero index"
            result["pages"] = indexed.get("indexedPages")

    if not text:
        path = attachment_path(client, lib, attachment_key)
        if path is None or not path.exists():
            return {
                **result,
                "error": (
                    "The attachment file is not on this machine. "
                    "It may not have been downloaded from Zotero storage yet."
                ),
            }
        try:
            text, total = extract_text(path, first_page, last_page)
            source = "extracted from the file"
            result["pages"] = total
        except Exception as exc:
            return {**result, "error": f"Could not read the PDF: {exc}"}

    result["source"] = source
    if len(text) > max_characters:
        result["truncated"] = True
        result["characters"] = len(text)
        text = text[:max_characters]
    result["text"] = text
    return result


def annotations(client: ZoteroClient, key: str, library: str | None = None) -> dict[str, Any]:
    """Highlights, notes and area annotations the reader made on a paper."""
    lib = client.library(library)

    item = client.get_json(f"{lib.prefix}/items/{key}")
    if item["data"].get("itemType") == "attachment":
        attachment_keys = [key]
        parent = None
    else:
        attachment_keys = [a["key"] for a in find_attachments(client, lib, key)]
        parent = summarise(lib, item)

    found = []
    for attachment_key in attachment_keys:
        for child in _children(client, lib, attachment_key, item_type="annotation"):
            data = child["data"]
            entry = {
                "type": data.get("annotationType", ""),
                "page": data.get("annotationPageLabel", ""),
                "colour": data.get("annotationColor", ""),
            }
            if data.get("annotationText"):
                entry["text"] = data["annotationText"]
            if data.get("annotationComment"):
                entry["comment"] = data["annotationComment"]
            tags = [t.get("tag") for t in data.get("tags") or []]
            if tags:
                entry["tags"] = tags
            found.append(entry)

    result: dict[str, Any] = {"key": key, "library": lib.key, "count": len(found), "annotations": found}
    if parent:
        result["item"] = parent
    if not found:
        result["note"] = "No annotations found on this item."
    return result


def notes(client: ZoteroClient, key: str, library: str | None = None) -> dict[str, Any]:
    """Notes attached to an item, as text rather than Zotero's HTML."""
    lib = client.library(library)
    found = [
        {
            "key": child["data"]["key"],
            "text": note_to_text(child["data"].get("note", "")),
            "tags": [t.get("tag") for t in child["data"].get("tags") or []],
        }
        for child in _children(client, lib, key)
        if child["data"].get("itemType") == "note"
    ]
    return {"key": key, "library": lib.key, "count": len(found), "notes": found}
