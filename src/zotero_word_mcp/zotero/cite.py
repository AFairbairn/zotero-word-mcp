"""Citations and bibliographies, rendered by Zotero itself.

Zotero's local API runs the same citeproc engine the desktop app uses, so
asking it for ``include=citation,bib`` with a style returns exactly what the
app would produce. No citation style is implemented here, and none should be.

Two behaviours of that endpoint need managing:

* The default style is Chicago, so a style is always sent explicitly.
* A style Zotero does not have is downloaded and permanently installed on
  request. A typo would silently add a style to someone's library and cost a
  network round trip, so requests are checked against the installed styles
  first.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..config import settings as default_settings
from .client import ZoteroClient
from .items import readable_cite

STYLE_BASE = "http://www.zotero.org/styles/"

_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)
_ID_RE = re.compile(r"<id>(.*?)</id>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class Style:
    """A CSL style installed in Zotero."""

    style_id: str
    title: str
    name: str  # the short name, e.g. "nature"

    def describe(self) -> dict[str, str]:
        return {"name": self.name, "title": self.title, "id": self.style_id}


def _data_dir(config: Settings) -> Path:
    return Path(config.data_dir).expanduser()


def installed_styles(config: Settings | None = None) -> list[Style]:
    """Styles present on disk.

    Zotero has no local API endpoint listing styles, so the style files in its
    data directory are read directly. They are plain CSL XML.
    """
    config = config or default_settings
    styles_dir = _data_dir(config) / "styles"
    if not styles_dir.is_dir():
        return []

    styles = []
    for path in sorted(styles_dir.glob("*.csl")):
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        title = _TITLE_RE.search(head)
        style_id = _ID_RE.search(head)
        if not style_id:
            continue
        styles.append(
            Style(
                style_id=style_id.group(1).strip(),
                title=title.group(1).strip() if title else path.stem,
                name=path.stem,
            )
        )
    return styles


def resolve_style(name: str | None, config: Settings | None = None) -> str:
    """Turn a style name into the id the API expects.

    Accepts a short name (``nature``), a full style id, or nothing, in which
    case the configured default is used. An unknown name raises rather than
    letting Zotero download something the caller did not mean.
    """
    config = config or default_settings
    wanted = (name or config.default_style).strip()

    if wanted.startswith("http"):
        candidate = wanted
        short = wanted.rsplit("/", 1)[-1]
    else:
        short = wanted
        candidate = STYLE_BASE + wanted

    styles = installed_styles(config)
    if not styles:
        # Nothing to check against, so trust the caller.
        return candidate

    for style in styles:
        if style.style_id == candidate or style.name == short:
            return style.style_id

    available = ", ".join(sorted(s.name for s in styles))
    raise ValueError(
        f"Style {wanted!r} is not installed in Zotero. Installed styles: {available}. "
        "Add others through Zotero's Settings, Cite pane."
    )


def _html_to_text(markup: str) -> str:
    """Flatten Zotero's rendered HTML into plain text.

    A numbered style wraps each entry in nested divs, one for the number and
    one for the text, so treating every closing div as a line break splits
    every reference in two. Only the entry boundaries become line breaks.
    """
    text = re.sub(r'<div class="csl-entry"', '\n<div class="csl-entry"', markup or "")
    text = html.unescape(_TAG_RE.sub("", text)).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


# Matches the number a numbered style puts at the start of a reference, in the
# forms Zotero's styles produce: "1. ", "1 ", "[1]", "(1)". Used only to
# recognise a numbered style, never to change one.
_ENTRY_NUMBER_RE = re.compile(r"^(?:\[|\()?\d+(?:\]|\))?[.)]?\s")

NUMBERED_STYLE_NOTE = (
    "This style numbers its references, and the number depends on where a "
    "citation falls in the document. Every entry here renders as 1 because each "
    "is rendered on its own. Zotero assigns the real numbers when the document "
    "is linked."
)

CROSS_LIBRARY_NOTE = (
    "These items come from more than one library. Zotero renders an ordered "
    "reference list one library at a time, so no combined list is given here. "
    "Zotero builds the document's bibliography from all of them together when "
    "the document is linked."
)


def is_numbered(rendered: str) -> bool:
    """Whether a rendered entry came from a style that numbers its references."""
    return bool(_ENTRY_NUMBER_RE.match(rendered.strip()))


def split_ref(ref: str, default_library: str | None) -> tuple[str, str]:
    """Split ``"1234567/ABCD2345"`` into a library and an item key.

    A search across every library returns keys from several of them, so a list
    of keys to cite routinely spans libraries. Accepting a qualified key means
    the caller does not have to group them first, and a bare key still works.
    """
    if "/" in ref:
        library, _, key = ref.rpartition("/")
        return library or (default_library or ""), key
    return default_library or "", ref


def render(
    client: ZoteroClient,
    keys: list[str],
    library: str | None = None,
    style: str | None = None,
    locale: str = "en-US",
) -> dict[str, Any]:
    """Render inline citations and bibliography entries for some items.

    Keys may be qualified with their library, as ``library/key``.
    """
    if not keys:
        raise ValueError("Name at least one item.")
    style_id = resolve_style(style, client.settings)

    entries = []
    for ref in keys:
        library_key, key = split_ref(ref, library)
        lib = client.library(library_key or None)
        try:
            item = client.get_json(
                f"{lib.prefix}/items/{key}",
                include="citation,bib,data",
                style=style_id,
                locale=locale,
            )
        except Exception as exc:
            entries.append({"key": key, "library": lib.key, "error": str(exc)})
            continue

        data = item.get("data", {})
        entries.append(
            {
                "key": key,
                "library": lib.key,
                "citation": _html_to_text(item.get("citation", "")),
                "bibliography": _html_to_text(item.get("bib", "")),
                "cite_label": readable_cite(data),
            }
        )

    result: dict[str, Any] = {
        "style": style_id,
        "locale": locale,
        "entries": entries,
    }

    # Each item is rendered on its own, so a numbered style calls every one of
    # them 1. Saying so is better than concatenating them into something that
    # looks like a reference list but is numbered wrongly.
    if any(is_numbered(e.get("bibliography", "")) for e in entries):
        result["note"] = NUMBERED_STYLE_NOTE

    return result


def bibliography(
    client: ZoteroClient,
    keys: list[str],
    library: str | None = None,
    style: str | None = None,
    locale: str = "en-US",
) -> dict[str, Any]:
    """A reference list for a set of items, ordered by Zotero.

    Keys may be qualified with their library, as ``library/key``. A request
    addresses one library, so an ordered list is only produced when every item
    comes from the same one. For a mixed list Zotero builds the document's
    bibliography when the document is linked.
    """
    if not keys:
        raise ValueError("Name at least one item.")
    style_id = resolve_style(style, client.settings)

    # Grouped by the resolved library, so "user/A" and a bare "B" from the
    # personal library count as one library.
    grouped: dict[str, list[str]] = {}
    for ref in keys:
        library_key, key = split_ref(ref, library)
        grouped.setdefault(client.library(library_key or None).key, []).append(key)

    result: dict[str, Any] = {
        "style": style_id,
        "locale": locale,
        "count": len(keys),
        "libraries": list(grouped),
    }

    if len(grouped) > 1:
        # Zotero orders and numbers a reference list in one pass over one
        # library. Stitching several passes together would mean renumbering and
        # reordering what Zotero produced, which is Zotero's job, not this
        # package's. The document's own bibliography covers all the libraries
        # together, so that is where an ordered list comes from.
        result["note"] = CROSS_LIBRARY_NOTE
        return result

    library_key = next(iter(grouped))
    lib = client.library(library_key)
    group = grouped[library_key]

    rendered = []
    # One citeproc pass per request, and the endpoint is unpaginated, so a long
    # list is chunked to keep it responsive.
    for start in range(0, len(group), 50):
        chunk = group[start : start + 50]
        response = client.get(
            f"{lib.prefix}/items",
            itemKey=",".join(chunk),
            format="bib",
            style=style_id,
            locale=locale,
        )
        response.raise_for_status()
        rendered.append(_html_to_text(response.text))

    result["bibliography"] = "\n".join(filter(None, rendered))
    if len(group) > 50:
        result["note"] = (
            "More than 50 references were rendered in separate passes, so a numbered "
            "style restarts at each block. Zotero numbers the document's own "
            "bibliography correctly."
        )
    return result
