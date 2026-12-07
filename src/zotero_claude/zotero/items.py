"""Shaping Zotero items into something compact enough to put in a prompt.

A raw Zotero item is large: abstracts run to several hundred words and most
fields are empty. Handing that to a model wastes the context it needs for the
actual work, so results are reduced to what a person would use to decide
whether a paper is the one they meant, plus the ``ref`` needed to cite it.
"""

from __future__ import annotations

import html
import re
from typing import Any

from .client import Library

# Item types that hang under another item: files, notes and highlights rather
# than works you would cite, file or edit as a reference.
CHILD_TYPES = {"attachment", "note", "annotation"}

_YEAR_RE = re.compile(r"(\d{4})")


def year_of(data: dict) -> str:
    match = _YEAR_RE.search(data.get("date", "") or "")
    return match.group(1) if match else ""


def creator_names(data: dict) -> list[str]:
    """Surnames of the authors, falling back to other creator roles."""
    creators = data.get("creators") or []
    authors = [c for c in creators if c.get("creatorType") == "author"] or creators
    names = []
    for creator in authors:
        name = creator.get("lastName") or creator.get("name") or ""
        if name:
            names.append(name)
    return names


def readable_cite(data: dict) -> str:
    """A short human label such as ``Lapp et al., 2025``.

    This is the placeholder a new citation field shows until Zotero refreshes
    it, so it is worth being readable.
    """
    names = creator_names(data)
    year = year_of(data)

    if not names:
        title = (data.get("title") or "Untitled").strip()
        short = title if len(title) <= 40 else title[:37] + "..."
        return f"{short}, {year}" if year else short

    if len(names) == 1:
        who = names[0]
    elif len(names) == 2:
        who = f"{names[0]} & {names[1]}"
    else:
        who = f"{names[0]} et al."

    return f"{who}, {year}" if year else who


def _author_summary(names: list[str], limit: int = 6) -> str:
    """A short author list, saying so when it has been cut short.

    Without the marker a truncated list reads as the complete one, which makes
    a paper look as though it has fewer authors than it does.
    """
    if len(names) <= limit:
        return ", ".join(names)
    return ", ".join(names[:limit]) + f", et al. ({len(names)} authors)"


def venue_of(data: dict) -> str:
    for key in ("publicationTitle", "bookTitle", "proceedingsTitle", "publisher", "repository"):
        value = data.get(key)
        if value:
            return value
    return ""


def summarise(library: Library, item: dict, include_abstract: bool = False) -> dict[str, Any]:
    """One search result, trimmed to what is useful for choosing a paper."""
    data = item.get("data", item)
    meta = item.get("meta", {})

    key = data.get("key", "")
    result: dict[str, Any] = {
        "key": key,
        "library": library.key,
        # Qualified form, so a list of items from several libraries can be
        # passed straight to the citation tools without grouping them first.
        "ref": f"{library.key}/{key}",
        "type": data.get("itemType", ""),
        "title": data.get("title", ""),
        "authors": _author_summary(creator_names(data)),
        "year": year_of(data),
    }

    venue = venue_of(data)
    if venue:
        result["venue"] = venue
    if data.get("DOI"):
        result["doi"] = data["DOI"]
    if meta.get("numChildren"):
        result["attachments"] = meta["numChildren"]
    if include_abstract and data.get("abstractNote"):
        abstract = data["abstractNote"]
        result["abstract"] = abstract if len(abstract) < 1200 else abstract[:1200] + "..."

    return result


def detail(library: Library, item: dict) -> dict[str, Any]:
    """Everything worth knowing about one item."""
    data = item.get("data", item)
    result = summarise(library, item, include_abstract=True)
    result.update(
        {
            "date": data.get("date", ""),
            "volume": data.get("volume", ""),
            "issue": data.get("issue", ""),
            "pages": data.get("pages", ""),
            "url": data.get("url", ""),
            "tags": [t.get("tag") for t in data.get("tags") or []],
            "extra": data.get("extra", ""),
            "creators": [
                {
                    "role": c.get("creatorType", ""),
                    "name": c.get("name") or " ".join(filter(None, [c.get("firstName"), c.get("lastName")])),
                }
                for c in data.get("creators") or []
            ],
        }
    )
    return {k: v for k, v in result.items() if v not in ("", [], None)}


def note_to_text(markup: str) -> str:
    """Zotero notes are HTML; a model reads the text better than the markup."""
    text = re.sub(r"<(br|/p|/div|/li|/h[1-6])\s*>", "\n", markup or "", flags=re.I)
    text = re.sub(r"<li\s*>", "- ", text, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", text).strip()
