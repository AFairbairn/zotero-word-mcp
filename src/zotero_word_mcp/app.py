"""The MCP app, the shared Zotero client, and the wrapper every tool goes through."""

from __future__ import annotations

import functools
import logging
import threading
from collections.abc import Callable
from typing import Any

import httpx
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from .config import settings
from .zotero.client import ZoteroClient

log = logging.getLogger("zotero_word_mcp")

mcp = FastMCP(
    "zotero-word-mcp",
    instructions=(
        "Search and read a local Zotero library, file and copy items between its "
        "libraries and collections, render citations, and put live Zotero citation "
        "fields into Word documents.\n\n"
        "There are two ways to cite in Word.\n\n"
        "With Word closed, to write or edit text and citations together: edit the .docx "
        "file, call word_citation_field for each citation, passing the file as `document`, "
        "and write its `ooxml` into the paragraph. The file needs no conversion afterwards.\n\n"
        "With the document open in Word, to add citations to text already there: call "
        "word_insert_citations with the item's `ref` and a phrase from the sentence it "
        "supports. The field goes in through Word, which saves it.\n\n"
        "Never edit the .docx of a document that is open in Word: Word saves its own copy "
        "over the change.\n\n"
        "To put an item from one library into a collection of another, such as a group, "
        "use zotero_copy_to_library. Collections only hold items of their own library."
    ),
)

READ_ONLY = {"readOnlyHint": True}
# Adds to the library or document and changes nothing already there.
ADDS = {"readOnlyHint": False, "destructiveHint": False}
# Changes or moves something that is already there.
CHANGES = {"readOnlyHint": False, "destructiveHint": True}

# FastMCP runs each synchronous tool in its own thread, and a client often
# sends several calls at once. Two Word edits at once move one selection
# between them, and two Zotero writes can race on an item's version. So
# anything that changes Zotero or Word runs one at a time.
_write_lock = threading.RLock()

_client: ZoteroClient | None = None


def client() -> ZoteroClient:
    global _client
    if _client is None:
        _client = ZoteroClient(settings)
    return _client


def _split_ref(kwargs: dict[str, Any]) -> None:
    """Accept a search result's ``ref`` (``1234567/KEY``) wherever a ``key`` is asked for."""
    key = kwargs.get("key")
    if isinstance(key, str) and "/" in key and "library" in kwargs:
        library, _, kwargs["key"] = key.rpartition("/")
        if not kwargs.get("library"):
            kwargs["library"] = library


def tool(annotations: dict[str, bool], *, exclusive: bool | None = None) -> Callable:
    """Register a tool. Failures become MCP errors with a message the model can act on.

    ``exclusive`` runs the tool under the write lock. It defaults to on for
    every tool that is not read-only.
    """
    if exclusive is None:
        exclusive = not annotations.get("readOnlyHint", False)

    def register(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            _split_ref(kwargs)
            try:
                if exclusive:
                    with _write_lock:
                        return fn(*args, **kwargs)
                return fn(*args, **kwargs)
            except ToolError:
                raise
            except httpx.HTTPStatusError as exc:
                path = exc.request.url.path.removeprefix("/api")
                if exc.response.status_code == 404:
                    raise ToolError(f"Zotero has nothing at {path}. Check the key and the library.") from exc
                raise ToolError(
                    f"Zotero answered {exc.response.status_code} for {path}: {exc.response.text[:200]}"
                ) from exc
            except (ValueError, LookupError, PermissionError, RuntimeError, OSError) as exc:
                raise ToolError(str(exc) or type(exc).__name__) from exc
            except Exception as exc:
                log.exception("%s failed", fn.__name__)
                raise ToolError(f"{type(exc).__name__}: {exc}") from exc

        return mcp.tool(annotations=annotations)(wrapper)

    return register
