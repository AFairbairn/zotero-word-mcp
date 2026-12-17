"""Tools that read Zotero: search, items, PDFs, notes, styles and rendered citations."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..app import READ_ONLY, client, tool
from ..config import settings
from ..zotero import cite as cite_module
from ..zotero import pdf as pdf_module
from ..zotero import search as search_module
from ..zotero.items import detail


@tool(READ_ONLY)
def zotero_status() -> dict[str, Any]:
    """Check that Zotero is reachable, and list the libraries available.

    Worth calling first if anything else fails, because the most common problem
    is Zotero's local API being switched off.
    """
    health = client().check()
    return {
        **health,
        "libraries": [
            {**lib.describe(), "can_change": client().may_write(lib)} for lib in client().libraries
        ],
        "default_style": settings.default_style,
        "writes_allowed_to": settings.write_scope_description(),
    }


@tool(READ_ONLY)
def zotero_search(
    query: Annotated[
        str, Field(description="What to look for: words from the title, author names, or a topic.")
    ] = "",
    library: Annotated[
        str | None, Field(description="Restrict to one library, by id or name. Omit to search all of them.")
    ] = None,
    limit: Annotated[int, Field(description="How many results to return.", ge=1, le=100)] = 20,
    precise: Annotated[
        bool,
        Field(
            description="Match titles, creators and years only. Narrower and slower; the default also searches notes, tags and PDF text."
        ),
    ] = False,
    item_type: Annotated[
        str | None, Field(description="Restrict to one Zotero item type, such as journalArticle or book.")
    ] = None,
    tag: Annotated[str | None, Field(description="Restrict to items carrying this tag.")] = None,
    collection: Annotated[str | None, Field(description="Restrict to a collection, by its key.")] = None,
    since_year: Annotated[int | None, Field(description="Earliest publication year to include.")] = None,
    until_year: Annotated[int | None, Field(description="Latest publication year to include.")] = None,
) -> dict[str, Any]:
    """Search the Zotero library, across every library unless one is named.

    Each result carries a `ref`. Pass it to word_insert_citations to cite the
    item in an open Word document, or to word_citation_field for a generated one.
    """
    return search_module.search(
        client(),
        query=query or None,
        library=library,
        limit=limit,
        precise=precise,
        item_type=item_type,
        tag=tag,
        collection=collection,
        since_year=since_year,
        until_year=until_year,
    )


@tool(READ_ONLY)
def zotero_list_collections(
    library: Annotated[str | None, Field(description="One library, by id or name. Omit for all.")] = None,
) -> dict[str, Any]:
    """List collections, so a search can be narrowed to one."""
    return search_module.collections(client(), library)


@tool(READ_ONLY)
def zotero_saved_searches(
    key: Annotated[
        str | None, Field(description="Run this saved search. Omit to list the saved searches instead.")
    ] = None,
    library: Annotated[str | None, Field(description="One library, by id or name.")] = None,
    limit: Annotated[int, Field(description="How many results when running one.", ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """List Zotero's saved searches, or run one of them.

    The local API can actually execute a saved search, which the web API cannot.
    """
    if key:
        return search_module.run_saved_search(client(), key, library, limit)
    return search_module.saved_searches(client(), library)


@tool(READ_ONLY)
def zotero_get_item(
    key: Annotated[str, Field(description="The item key, from a search result.")],
    library: Annotated[
        str | None, Field(description="The library holding it. Defaults to the personal library.")
    ] = None,
) -> dict[str, Any]:
    """Full metadata for one item, including its abstract and tags."""
    lib = client().library(library)
    item = client().get_json(f"{lib.prefix}/items/{key}")
    return detail(lib, item)


@tool(READ_ONLY)
def zotero_read_pdf(
    key: Annotated[str, Field(description="The item key, or an attachment key.")],
    library: Annotated[str | None, Field(description="The library holding it.")] = None,
    first_page: Annotated[
        int | None,
        Field(
            description="First page to read. Reading a range extracts from the file rather than Zotero's index.",
            ge=1,
        ),
    ] = None,
    last_page: Annotated[int | None, Field(description="Last page to read.", ge=1)] = None,
    max_characters: Annotated[
        int, Field(description="Stop after this many characters.", ge=1000, le=200000)
    ] = 40000,
) -> dict[str, Any]:
    """Read the text of a paper, from Zotero's index or from the PDF itself."""
    return pdf_module.read(client(), key, library, first_page, last_page, max_characters)


@tool(READ_ONLY)
def zotero_get_annotations(
    key: Annotated[str, Field(description="The item key, or an attachment key.")],
    library: Annotated[str | None, Field(description="The library holding it.")] = None,
) -> dict[str, Any]:
    """The highlights and comments the reader made on a paper.

    Useful for finding what someone already thought was important in a paper,
    rather than re-reading the whole thing.
    """
    return pdf_module.annotations(client(), key, library)


@tool(READ_ONLY)
def zotero_get_notes(
    key: Annotated[str, Field(description="The item key.")],
    library: Annotated[str | None, Field(description="The library holding it.")] = None,
) -> dict[str, Any]:
    """The notes attached to an item, as plain text."""
    return pdf_module.notes(client(), key, library)


@tool(READ_ONLY)
def zotero_list_styles() -> dict[str, Any]:
    """List the citation styles installed in Zotero.

    Only these can be used. Asking for anything else would make Zotero download
    and permanently install it.
    """
    styles = cite_module.installed_styles(settings)
    return {
        "default": settings.default_style,
        "count": len(styles),
        "styles": [style.describe() for style in styles],
    }


@tool(READ_ONLY)
def zotero_cite(
    keys: Annotated[
        list[str],
        Field(
            description="Items to cite. Use the `ref` field from a search result, which carries the library, such as '1234567/ABCD2345'. A bare key also works when `library` is given."
        ),
    ],
    library: Annotated[str | None, Field(description="The library holding them.")] = None,
    style: Annotated[
        str | None,
        Field(description="A style name such as 'nature' or 'apa'. Defaults to the configured style."),
    ] = None,
    locale: Annotated[str, Field(description="Language for the citation.")] = "en-US",
    reference_list: Annotated[
        bool,
        Field(
            description="Also build a reference list, ordered by the style's own rules rather than the order given."
        ),
    ] = True,
) -> dict[str, Any]:
    """Render inline citations and a reference list, formatted by Zotero itself.

    Use this to show how something will read. To put citations into a document,
    use word_insert_citations.

    In a numbered style each inline citation renders as `1`, because each item
    is rendered on its own. Real numbering is assigned when a document is
    linked and Zotero sees the citations in order.
    """
    rendered = cite_module.render(client(), keys, library, style, locale)
    if reference_list:
        # Zotero orders and numbers a reference list in one pass over one
        # library, so it only produces one when every item comes from the
        # same library. Otherwise it returns an explanation instead, and
        # there is no list to copy across.
        ordered = cite_module.bibliography(client(), keys, library, style, locale)
        if "bibliography" in ordered:
            rendered["bibliography"] = ordered["bibliography"]
        if "note" in ordered:
            rendered["note"] = ordered["note"]
    return rendered
