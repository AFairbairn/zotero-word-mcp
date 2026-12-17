"""Naming a Zotero item, and one cited source with its citation options."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..zotero.client import USER_ALIASES

# The local API calls the personal library 0. Zotero writes the real user id
# into a citation field, which the item lookup supplies when Zotero is running.
LOCAL_USER_ID = "0"

# CSL locator labels, longest first so that "sub verbo" beats "verbo".
_LOCATOR_LABELS: dict[str, str] = {
    "sub verbo": "sub verbo",
    "paragraph": "paragraph",
    "section": "section",
    "chapter": "chapter",
    "figure": "figure",
    "volume": "volume",
    "column": "column",
    "folio": "folio",
    "issue": "issue",
    "opus": "opus",
    "note": "note",
    "page": "page",
    "part": "part",
    "book": "book",
    "line": "line",
    "verse": "verse",
    "para": "paragraph",
    "sec": "section",
    "chap": "chapter",
    "ch": "chapter",
    "fig": "figure",
    "vol": "volume",
    "col": "column",
    "pp": "page",
    "p": "page",
    "n": "note",
    "v": "verse",
}

_LOCATOR_RE = re.compile(
    r"^\s*(" + "|".join(sorted(_LOCATOR_LABELS, key=len, reverse=True)) + r")\.?\s+(.+)$",
    re.IGNORECASE,
)


class RefError(ValueError):
    """An item reference could not be understood."""


def library_segment(library_type: str) -> str:
    """The path segment Zotero uses for a library type, in API paths and URIs."""
    return "users" if library_type == "user" else "groups"


@dataclass(frozen=True)
class ItemRef:
    """One Zotero item: its library and its key."""

    library_type: str  # "user" or "group"
    library_id: str  # group id, or "0" for the personal library
    item_key: str

    @property
    def api_path(self) -> str:
        return f"/{library_segment(self.library_type)}/{self.library_id}/items/{self.item_key}"

    @property
    def zotero_uri(self) -> str:
        """The URI Zotero matches on when it refreshes a citation field."""
        return f"http://zotero.org{self.api_path}"


@dataclass
class Source:
    """One item in a citation, with its prefix, suffix, locator and author option."""

    ref: ItemRef
    prefix: str = ""
    locator: str = ""
    suffix: str = ""
    suppress_author: bool = False

    def to_citation_item(self) -> dict:
        """The ``citationItems`` entry for this source, without item data."""
        item: dict = {"uris": [self.ref.zotero_uri]}
        if self.prefix:
            item["prefix"] = self.prefix
        if self.suffix:
            item["suffix"] = self.suffix
        if self.locator:
            label, locator = split_locator(self.locator)
            item["locator"] = locator
            item["label"] = label
        if self.suppress_author:
            item["suppress-author"] = True
        return item


def split_locator(locator: str) -> tuple[str, str]:
    """Split ``"p. 45"`` into ``("page", "45")``. A bare number is a page."""
    match = _LOCATOR_RE.match(locator)
    if match:
        return _LOCATOR_LABELS[match.group(1).lower()], match.group(2).strip()
    return "page", locator.strip()


def parse_uri(uri: str) -> ItemRef:
    """Parse a Zotero item URI, or the short ``zu:0:KEY`` / ``zg:123:KEY`` form."""
    uri = uri.strip()

    short = re.match(r"^(zu|zg):([^:]*):(.+)$", uri)
    if short:
        prefix, library_id, key = short.groups()
        library_type = "user" if prefix == "zu" else "group"
        return ItemRef(library_type, library_id.strip() or LOCAL_USER_ID, key.strip())

    full = re.match(r"^https?://zotero\.org/(users|groups)/([^/]+)/items/([^/]+)$", uri)
    if full:
        segment, library_id, key = full.groups()
        return ItemRef("user" if segment == "users" else "group", library_id, key)

    # Zotero writes /users/local/<hash>/items/KEY for a library that never synced.
    local = re.match(r"^https?://zotero\.org/users/local/[^/]+/items/([^/]+)$", uri)
    if local:
        return ItemRef("user", LOCAL_USER_ID, local.group(1))

    raise RefError(f"Unrecognised item URI: {uri!r}")


def parse_ref(ref: str, library: str | None = None) -> ItemRef:
    """Parse a search result's ``ref`` (``123/KEY`` or ``user/KEY``), a URI, or a bare key.

    A bare key belongs to ``library``, or to the personal library when none is given.
    """
    ref = ref.strip()
    if ref.startswith(("zu:", "zg:", "http://", "https://")):
        return parse_uri(ref)
    library_key, _, key = ref.rpartition("/")
    library_key = library_key or (library or "user")
    if not key:
        raise RefError(f"No item key in {ref!r}.")
    if library_key in USER_ALIASES:
        return ItemRef("user", LOCAL_USER_ID, key)
    if library_key.isdigit():
        return ItemRef("group", library_key, key)
    raise RefError(f"Unknown library {library_key!r} in {ref!r}. Use 'user' or a group id.")
