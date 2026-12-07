"""Tools that change Zotero: add and correct items, tag, file, copy, attach and merge."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..app import ADDS, CHANGES, client, tool
from ..zotero import attach, filing, merge
from ..zotero import write as write_module


@tool(ADDS)
def zotero_add_item(
    identifier: Annotated[
        str | None,
        Field(description="A DOI, or a URL or citation containing one. Leave out for an item without a DOI."),
    ] = None,
    item_type: Annotated[
        str | None,
        Field(
            description="For an item without a DOI: its Zotero type, e.g. report, thesis, book, bookSection, journalArticle, webpage."
        ),
    ] = None,
    fields: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Zotero field names and values, e.g. "
                '{"title": "...", "date": "2004", "institution": "...", "place": "Havana", "url": "..."}. '
                "Needed without a DOI, with at least a title. With a DOI, these replace what the DOI record gave."
            )
        ),
    ] = None,
    creators: Annotated[
        list[dict[str, str]] | None,
        Field(
            description=(
                "The creators in order. Each has lastName and firstName, or a single name for an "
                "organisation, and a creatorType that defaults to author."
            )
        ),
    ] = None,
    library: Annotated[
        str | None, Field(description="Which library to add it to. Defaults to the personal library.")
    ] = None,
    collection: Annotated[str | None, Field(description="Collection key to file it under.")] = None,
    tags: Annotated[list[str] | None, Field(description="Tags to add.")] = None,
) -> dict[str, Any]:
    """Add an item to Zotero, from a DOI or from metadata you give.

    With a DOI, the metadata comes from doi.org. Without one, give item_type,
    fields and creators: field names and creator roles are checked against
    Zotero's schema for that type, and nothing is written if any is wrong.
    Attach its PDF afterwards with zotero_attach_file. Zotero may ask
    permission the first time something is written.
    """
    return write_module.add_item(client(), identifier, library, collection, tags, item_type, fields, creators)


@tool(ADDS)
def zotero_add_note(
    key: Annotated[str, Field(description="The item to attach the note to.")],
    text: Annotated[str, Field(description="The note. Plain text or HTML.")],
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
) -> dict[str, Any]:
    """Attach a note to an item in Zotero."""
    return write_module.add_note(client(), key, text, library)


@tool(ADDS)
def zotero_add_tags(
    key: Annotated[str, Field(description="The item to tag.")],
    tags: Annotated[list[str], Field(description="Tags to add. Existing tags are kept.")],
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
) -> dict[str, Any]:
    """Add tags to an item."""
    return write_module.add_tags(client(), key, tags, library)


@tool(CHANGES)
def zotero_remove_tags(
    key: Annotated[str, Field(description="The item to remove tags from.")],
    tags: Annotated[
        list[str], Field(description="Tags to remove. Names must match exactly, including case.")
    ],
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
) -> dict[str, Any]:
    """Remove tags from an item, keeping its other tags.

    Returns the tags removed, any named tags the item did not have, and the
    tags it has now. The tag stays in the library while other items use it.
    """
    return write_module.remove_tags(client(), key, tags, library)


@tool(CHANGES)
def zotero_update_item(
    key: Annotated[str, Field(description="The item to correct.")],
    fields: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Zotero field names and their new values, e.g. "
                '{"title": "...", "date": "2021", "pages": "12-20", "DOI": "10.1/x"}. '
                "An empty string clears a field. Other fields are left as they are."
            )
        ),
    ] = None,
    creators: Annotated[
        list[dict[str, str]] | None,
        Field(
            description=(
                "The complete creator list, in order, replacing the current one. Each entry has "
                "lastName and firstName, or a single name for an organisation, and a "
                "creatorType that defaults to author. Leave out to keep the creators."
            )
        ),
    ] = None,
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
    item_type: Annotated[
        str | None,
        Field(description="A new Zotero item type, e.g. journalArticle, book, bookSection, report, thesis."),
    ] = None,
) -> dict[str, Any]:
    """Correct an existing item's metadata: its type, title, date, journal, pages, DOI, authors and so on.

    Read the item with zotero_get_item first. Field names are checked against
    the item's type (the new type, if one is given), and nothing is written if
    any is wrong. A type change migrates fields as the Zotero app does: a field
    with an equivalent moves to it (publicationTitle becomes bookTitle), and a
    field the new type lacks goes into Extra, so nothing is lost. Returns each
    changed field's old and new value. Zotero refuses the change if the item
    was edited in the app since it was read; read it again and retry.
    """
    return write_module.update_item(client(), key, fields, creators, library, item_type)


@tool(ADDS)
def zotero_add_to_collection(
    key: Annotated[str, Field(description="The item to file.")],
    collection: Annotated[str, Field(description="Collection key, from zotero_list_collections.")],
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
) -> dict[str, Any]:
    """File an item into a collection, leaving any others it belongs to.

    The collection must be in the item's own library. For a collection in
    another library, such as a group, use zotero_copy_to_library.
    """
    return filing.add_to_collection(client(), key, collection, library)


@tool(CHANGES)
def zotero_remove_from_collection(
    key: Annotated[str, Field(description="The item to take out.")],
    collection: Annotated[str, Field(description="Collection key, from zotero_list_collections.")],
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
) -> dict[str, Any]:
    """Take an item out of a collection. The item stays in the library and its other collections."""
    return filing.remove_from_collection(client(), key, collection, library)


@tool(CHANGES)
def zotero_move_to_collection(
    key: Annotated[str, Field(description="The item to move.")],
    from_collection: Annotated[str, Field(description="The collection to take it out of.")],
    to_collection: Annotated[str, Field(description="The collection to file it in.")],
    library: Annotated[
        str | None, Field(description="The library holding the item and both collections.")
    ] = None,
) -> dict[str, Any]:
    """Move an item from one collection to another in the same library."""
    return filing.move_to_collection(client(), key, from_collection, to_collection, library)


@tool(ADDS)
def zotero_create_collection(
    name: Annotated[str, Field(description="The new collection's name.")],
    parent: Annotated[
        str | None, Field(description="Key of the collection to put it inside. Omit for the top level.")
    ] = None,
    library: Annotated[str | None, Field(description="The library to create it in, by id or name.")] = None,
) -> dict[str, Any]:
    """Create a collection. If one of that name is already in the same place, it is reused."""
    return filing.create_collection(client(), name, parent, library)


@tool(ADDS)
def zotero_copy_to_library(
    key: Annotated[str, Field(description="The item to copy.")],
    to_library: Annotated[
        str, Field(description="The library to copy it into, by id or name, such as a group.")
    ],
    collection: Annotated[
        str | None, Field(description="A collection in that library to file the copy in.")
    ] = None,
    library: Annotated[str | None, Field(description="The library the item is in now.")] = None,
) -> dict[str, Any]:
    """Copy an item into another library, such as from My Library into a group, as Zotero's drag and drop does.

    The copy gets the item's metadata, tags, notes, stored files and web
    links. The original stays where it is, and the two are linked so the
    same item is not copied twice: a second call files the existing copy
    instead. Linked files and PDF annotations are not copied.
    """
    return filing.copy_to_library(client(), key, to_library, collection, library)


@tool(ADDS)
def zotero_attach_file(
    key: Annotated[str, Field(description="The item to attach the file to, usually a paper.")],
    source: Annotated[
        str,
        Field(
            description=(
                "A path to a file on this computer, or an http(s) URL. A URL is downloaded "
                "by the Zotero server on this computer, so it works when the caller has no "
                "internet access. Give a direct link to the PDF, not the article's web page."
            )
        ),
    ],
    title: Annotated[
        str | None, Field(description='The attachment title. Defaults to "Full Text PDF" for a PDF.')
    ] = None,
    library: Annotated[str | None, Field(description="The library holding the item.")] = None,
) -> dict[str, Any]:
    """Attach a PDF or other file to an item, stored in Zotero like one saved by the Connector.

    Zotero indexes the file, so zotero_read_pdf can read it afterwards. A URL
    that returns a web page instead of a file is refused before anything is
    written. Zotero may ask permission the first time something is written.
    """
    return attach.attach_file(client(), key, source, title, library)


@tool(CHANGES)
def zotero_merge_items(
    master: Annotated[str, Field(description="The item to keep. Its fields are kept as they are.")],
    others: Annotated[list[str], Field(description="Duplicates of the master, to merge into it.")],
    library: Annotated[str | None, Field(description="The library holding the items.")] = None,
) -> dict[str, Any]:
    """Merge duplicate items into one, as Zotero's Merge Items does.

    The master keeps its own fields and gains the others' tags, collections and
    related items. Their notes and attachments, with annotations, move under
    it. The others go to the trash, so a mistake can be undone there, and
    citations of them in Word documents point to the master after a refresh.
    All items must have one type; change it with zotero_update_item first. To
    keep a better value from a duplicate, set it on the master with
    zotero_update_item before merging.
    """
    return merge.merge_items(client(), master, others, library)
