"""Searching across every library Zotero knows about.

Three things were measured against a real library of 37,000 items across seven
libraries, and each one shaped this module:

* The local API searches one library per request, and Zotero handles requests
  one at a time. Running the fan-out in threads gained nothing, so it is a
  plain loop.
* ``qmode=titleCreatorYear``, the quick search, costs a flat second per
  request whatever the library's size. ``qmode=everything`` costs about a
  quarter of that and searches notes, tags and indexed PDF text as well. So
  the broader mode is both faster and more useful, and is the default.
* ``itemType=-attachment || note`` looks like it excludes attachments and
  notes. It does not; it behaves as though no filter were given, so searches
  come back full of items called "PDF" and "Snapshot". The ``/items/top``
  endpoint excludes child items structurally and is used instead.

Across all seven libraries a three-word query takes about two seconds.
"""

from __future__ import annotations

import re
from typing import Any

from .client import Library, ZoteroClient
from .items import CHILD_TYPES, summarise, year_of

QUICK = "titleCreatorYear"
EVERYTHING = "everything"

_PUNCT = re.compile(r"[^a-z0-9 ]+")
_SPACE = re.compile(r"\s+")


def _search_one(
    client: ZoteroClient,
    library: Library,
    query: str | None,
    limit: int,
    mode: str,
    item_type: str | None,
    tag: str | None,
    collection: str | None,
) -> list[tuple[Library, dict]]:
    """One library's matches. Raises if the library cannot be searched."""
    # /items/top excludes attachments, notes and annotations at the source.
    path = f"{library.prefix}/items/top"
    if collection:
        path = f"{library.prefix}/collections/{collection}/items/top"

    items = client.get_json(
        path,
        q=query or None,
        qmode=mode if query else None,
        # Only a positive item type filter is reliable here.
        itemType=item_type or None,
        tag=tag,
        limit=limit,
    )
    return [(library, item) for item in items]


def _normalised_title(data: dict) -> str:
    title = (data.get("title") or "").lower()
    return _SPACE.sub(" ", _PUNCT.sub(" ", title)).strip()


_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", re.I)


def normalise_doi(doi: str) -> str:
    """Reduce a DOI to its bare form.

    Zotero stores whatever the source gave it, so the same paper can hold
    ``10.1016/j.x`` in one library and ``https://doi.org/10.1016/j.x`` in
    another. Comparing them unchanged makes one paper look like two.
    """
    return _DOI_PREFIX_RE.sub("", (doi or "").strip()).strip("/").lower()


def _identity(data: dict) -> str:
    """What makes two records the same work, for deduplication."""
    doi = normalise_doi(data.get("DOI") or "")
    if doi:
        return f"doi:{doi}"
    title = _normalised_title(data)
    if title:
        return f"title:{title}|{year_of(data)}"
    return f"key:{data.get('key', '')}"


def _within_years(data: dict, since: int | None, until: int | None) -> bool:
    if not since and not until:
        return True
    found = year_of(data)
    if not found:
        return False
    year = int(found)
    return not (since and year < since) and not (until and year > until)


def search(
    client: ZoteroClient,
    query: str | None = None,
    library: str | None = None,
    limit: int = 20,
    precise: bool = False,
    item_type: str | None = None,
    tag: str | None = None,
    collection: str | None = None,
    since_year: int | None = None,
    until_year: int | None = None,
) -> dict[str, Any]:
    """Search one library, or every library when none is named.

    ``precise`` switches to matching titles, creators and years only, which is
    narrower and slower. The default also matches notes, tags and PDF text.
    """
    libraries = [client.library(library)] if library else client.libraries
    if collection:
        # A collection belongs to one library. Zotero ignores a key it does not
        # know and searches the whole library, so the key is checked first.
        libraries = [lib for lib in libraries if _has_collection(client, lib, collection)]
        if not libraries:
            raise ValueError(
                f"No collection {collection!r} in {'that library' if library else 'any library'}. "
                "List them with zotero_list_collections."
            )
    mode = QUICK if precise else EVERYTHING

    # Over-fetch per library so that deduplication does not leave a short list.
    per_library = max(limit, 10) if len(libraries) > 1 else limit

    found: list[tuple[Library, dict]] = []
    errors = []
    for lib in libraries:
        # One unreadable library must not sink the whole search, but it is
        # reported, so an empty result is not mistaken for no matches.
        try:
            found.extend(_search_one(client, lib, query, per_library, mode, item_type, tag, collection))
        except Exception as exc:
            errors.append(_library_error(lib, exc))
    if errors and len(errors) == len(libraries):
        raise RuntimeError("The search failed in every library: " + "; ".join(e["error"] for e in errors))

    merged: dict[str, dict[str, Any]] = {}
    for lib, item in found:
        data = item.get("data", {})
        # A PDF filed with no parent item is itself a top-level item, so it
        # survives /items/top. It is a file rather than something to cite.
        if data.get("itemType") in CHILD_TYPES:
            continue
        if not _within_years(data, since_year, until_year):
            continue

        identity = _identity(data)
        if identity in merged:
            # The same work again. It may be in another library, or filed twice
            # in this one, so the list is kept unique and excludes the library
            # the result itself came from.
            existing = merged[identity]
            if lib.key != existing["library"]:
                elsewhere = existing.setdefault("also_in", [])
                if lib.key not in elsewhere:
                    elsewhere.append(lib.key)
            continue
        merged[identity] = summarise(lib, item)

    ranked = _rank(list(merged.values()), query)[:limit]
    result: dict[str, Any] = {
        "query": query,
        "mode": "precise" if precise else "broad",
        "searched": [lib.name for lib in libraries],
        "count": len(ranked),
        "results": ranked,
    }
    if errors:
        result["errors"] = errors
    return result


def _has_collection(client: ZoteroClient, lib: Library, collection: str) -> bool:
    return client.get(f"{lib.prefix}/collections/{collection}").status_code == 200


def _library_error(lib: Library, exc: Exception) -> dict[str, str]:
    text = str(exc)
    if "404" in text:
        text = "not found (check the collection key, tag or item type)"
    return {"library": lib.key, "name": lib.name, "error": text or type(exc).__name__}


def _rank(results: list[dict[str, Any]], query: str | None) -> list[dict[str, Any]]:
    """Order a merged list so the most likely match is first.

    Zotero decided what matches. This only decides the order once several
    libraries' results are in one list, preferring title and author hits over a
    match buried in a PDF, and newer work over older.
    """
    if not query:
        return results

    terms = [t for t in query.lower().split() if t]

    def score(result: dict[str, Any]) -> tuple[int, int]:
        title = (result.get("title") or "").lower()
        authors = (result.get("authors") or "").lower()
        hits = sum(1 for term in terms if term in title)
        hits += sum(1 for term in terms if term in authors)
        if terms and all(term in title for term in terms):
            hits += len(terms)
        year = result.get("year") or ""
        return (-hits, -int(year) if year.isdigit() else 0)

    return sorted(results, key=score)


def collections(client: ZoteroClient, library: str | None = None) -> dict[str, Any]:
    """The collections of one library, or of every library."""
    libraries = [client.library(library)] if library else client.libraries
    out, errors = [], []
    for lib in libraries:
        try:
            found = client.get_json(f"{lib.prefix}/collections", limit=None)
        except Exception as exc:
            errors.append(_library_error(lib, exc))
            continue
        out.append(
            {
                "library": lib.key,
                "name": lib.name,
                "collections": [
                    {
                        "key": c["data"]["key"],
                        "name": c["data"]["name"],
                        "parent": c["data"].get("parentCollection") or None,
                        "items": c.get("meta", {}).get("numItems", 0),
                    }
                    for c in found
                ],
            }
        )
    return {"libraries": out, **({"errors": errors} if errors else {})}


def saved_searches(client: ZoteroClient, library: str | None = None) -> dict[str, Any]:
    """Saved searches. The local API can run these; the web API cannot."""
    libraries = [client.library(library)] if library else client.libraries
    out, errors = [], []
    for lib in libraries:
        try:
            found = client.get_json(f"{lib.prefix}/searches", limit=None)
        except Exception as exc:
            errors.append(_library_error(lib, exc))
            continue
        for item in found:
            out.append({"library": lib.key, "key": item["data"]["key"], "name": item["data"]["name"]})
    return {"saved_searches": out, **({"errors": errors} if errors else {})}


def run_saved_search(
    client: ZoteroClient, key: str, library: str | None = None, limit: int = 50
) -> dict[str, Any]:
    lib = client.library(library)
    items = client.get_json(f"{lib.prefix}/searches/{key}/items", limit=limit)
    return {
        "library": lib.key,
        "count": len(items),
        "results": [summarise(lib, item) for item in items],
    }
