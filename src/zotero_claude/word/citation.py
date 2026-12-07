"""One Zotero citation, ready to put into a Word document.

A field built here looks like one Zotero made itself:

* ``citationItems`` carry the item's URI and its ``itemData``, taken from the
  local API. Zotero matches on the URI when it refreshes, and falls back to
  the embedded data on a machine that does not have the item.
* ``properties.formattedCitation`` and ``plainCitation`` both hold the
  placeholder shown in the document, such as ``(Hughes et al., 2022)``.
  Zotero compares ``plainCitation`` with the visible text to decide whether
  someone edited the citation by hand. They match, so Zotero reformats the
  field on refresh without asking.

When Zotero cannot be reached the field carries only the URIs, and Zotero
fills in the rest on refresh. When Zotero is reachable and an item is not in
it, building the citation fails, so a typo never becomes a broken citation.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx
from lxml import etree

from .docx_fields import build_citation_data, citation_code, field_runs, random_citation_id
from .refs import ItemRef, Source, parse_ref

if TYPE_CHECKING:
    from ..zotero.client import ZoteroClient

# Zotero refreshes itemData from the library anyway; an abstract only makes the
# field code long.
_DROPPED_CSL_FIELDS = {"abstract"}


class ItemNotFound(LookupError):
    """Zotero is running and does not have the item."""


@dataclass(frozen=True)
class ItemInfo:
    """What a citation needs to know about one item."""

    uri: str
    label: str = ""  # e.g. "Hughes et al., 2022"
    year: str = ""
    item_data: dict | None = None


ItemLookup = Callable[[ItemRef], ItemInfo]


def offline_lookup(ref: ItemRef) -> ItemInfo:
    """Item details when Zotero is not consulted: the URI and nothing else."""
    return ItemInfo(uri=ref.zotero_uri)


def zotero_lookup(client: ZoteroClient) -> ItemLookup:
    """Look items up in the running Zotero, once each.

    An item Zotero does not have raises `ItemNotFound`. If Zotero stops
    answering part way, the item falls back to its bare URI.
    """
    from ..zotero.items import readable_cite, year_of

    cache: dict[ItemRef, ItemInfo] = {}

    def lookup(ref: ItemRef) -> ItemInfo:
        if ref in cache:
            return cache[ref]
        try:
            item = client.get_json(ref.api_path, include="data,csljson")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                where = "My Library" if ref.library_type == "user" else f"library {ref.library_id}"
                raise ItemNotFound(
                    f"There is no item {ref.item_key} in {where}. Check the ref from the search result."
                ) from exc
            cache[ref] = offline_lookup(ref)
            return cache[ref]
        except Exception:
            cache[ref] = offline_lookup(ref)
            return cache[ref]

        data = item.get("data", {})
        csl = item.get("csljson")
        if isinstance(csl, str):
            csl = json.loads(csl)
        if isinstance(csl, list):
            csl = csl[0] if csl else None
        item_data = None
        if csl:
            item_data = {k: v for k, v in csl.items() if k not in _DROPPED_CSL_FIELDS}
        cache[ref] = ItemInfo(
            # The CSL id is the URI Zotero itself writes into a field. It names
            # the real user id, where the local API names user 0.
            uri=(csl or {}).get("id") or ref.zotero_uri,
            label=readable_cite(data),
            year=year_of(data),
            item_data=item_data,
        )
        return cache[ref]

    return lookup


@dataclass
class Citation:
    """A citation of one or more items, as a Word field."""

    citation_items: list[dict]
    display_text: str
    citation_id: str = ""

    def __post_init__(self) -> None:
        # Fixed once, so the code is the same however often it is asked for.
        if not self.citation_id:
            self.citation_id = random_citation_id()

    @property
    def data(self) -> dict:
        data = build_citation_data(self.citation_items, self.citation_id)
        data["properties"] = {
            "formattedCitation": self.display_text,
            "plainCitation": self.display_text,
            "noteIndex": 0,
        }
        return data

    @property
    def code(self) -> str:
        """The field code, `` ADDIN ZOTERO_ITEM CSL_CITATION {...} ``."""
        return citation_code(self.data)

    def runs(self, rpr: etree._Element | None = None) -> list[etree._Element]:
        """The five ``w:r`` elements that make up the field."""
        return field_runs(self.code, self.display_text, rpr)

    def ooxml(self) -> str:
        """The field's runs as WordprocessingML, to paste inside a ``w:p``."""
        return "".join(etree.tostring(run, encoding="unicode") for run in self.runs())


def _item_label(source: Source, info: ItemInfo) -> str:
    if source.suppress_author:
        return info.year or info.label or "Citation"
    return info.label or "Citation"


def build_citation(sources: list[Source], lookup: ItemLookup = offline_lookup) -> Citation:
    """Build one citation covering every source given, in order."""
    if not sources:
        raise ValueError("A citation needs at least one item.")

    items = []
    labels = []
    for source in sources:
        info = lookup(source.ref)
        item = source.to_citation_item()
        item["uris"] = [info.uri]
        if info.item_data:
            item["itemData"] = info.item_data

        label = _item_label(source, info)
        if source.locator:
            label = f"{label}, {source.locator}"
        if source.prefix:
            label = f"{source.prefix} {label}"
        if source.suffix:
            label = f"{label} {source.suffix}"

        items.append(item)
        labels.append(label)

    return Citation(citation_items=items, display_text="(" + "; ".join(labels) + ")")


def source(
    ref: str,
    prefix: str = "",
    suffix: str = "",
    locator: str = "",
    suppress_author: bool = False,
    library: str | None = None,
) -> Source:
    """One cited source, from a search result's ``ref``, a Zotero URI, or a bare key."""
    return Source(
        ref=parse_ref(ref, library),
        prefix=prefix,
        locator=locator,
        suffix=suffix,
        suppress_author=suppress_author,
    )
