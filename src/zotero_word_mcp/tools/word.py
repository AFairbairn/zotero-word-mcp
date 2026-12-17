"""Tools that put Zotero citations into Word documents."""

from __future__ import annotations

import time
from typing import Annotated, Any

from lxml import etree
from pydantic import BaseModel, Field

from ..app import ADDS, CHANGES, READ_ONLY, client, tool
from ..config import settings
from ..word import applescript as word
from ..word import inword, verify
from ..word.citation import ItemLookup, build_citation, offline_lookup, source, zotero_lookup
from ..word.docx_fields import DocumentPreferences, bibliography_field
from ..word.refs import Source as CitedSource
from ..zotero import cite as cite_module


class Source(BaseModel):
    """One item in a citation, with its citation options."""

    ref: str = Field(
        description="The `ref` from a search result, such as '1234567/ABCD2345' or 'user/ABCD1234'."
    )
    prefix: str = Field("", description="Text before the item, such as 'see'.")
    suffix: str = Field("", description="Text after the item, such as 'for a review'.")
    locator: str = Field(
        "", description="A page or other locator, such as 'p. 45' or 'chap. 3'. A bare number is a page."
    )
    suppress_author: bool = Field(
        False,
        description="Leave the author out, for 'Smith (2020) showed' where the name is already in the sentence.",
    )


class Insertion(BaseModel):
    """One citation to put into an open document."""

    after: str = Field(
        description="A phrase from the document, copied exactly. The citation goes straight after it, preceded by a space. Usually the end of the sentence before its full stop."
    )
    sources: list[Source] = Field(description="The items cited together at this point, in order.")
    occurrence: int | None = Field(
        None,
        description="Which occurrence of the phrase is meant, counting from 1. Omit when the phrase is unique, which is safer.",
        ge=1,
    )
    space: bool = Field(
        True,
        description="Put a space before the citation. Set false for superscript number styles such as Nature, where the number touches the word.",
    )


def _cited(sources: list[Source], library: str | None) -> list[CitedSource]:
    lib = client().library(library).key if library else None
    return [
        source(
            s.ref,
            prefix=s.prefix,
            suffix=s.suffix,
            locator=s.locator,
            suppress_author=s.suppress_author,
            library=lib,
        )
        for s in sources
    ]


def _lookup() -> ItemLookup:
    """Item data from Zotero when it is running; bare URIs when it is not."""
    try:
        client().check()
    except Exception:
        return offline_lookup
    return zotero_lookup(client())


def _style_id(style: str | None) -> str:
    """The full style id for a name such as 'nature', or the configured default."""
    return cite_module.resolve_style(style or settings.default_style, settings)


def _describe_document(target: word.WordDocument) -> dict[str, Any]:
    """One document's state, in Word and on disk."""
    result: dict[str, Any] = target.describe()
    try:
        state = inword.read_state(target)
        result["in_word"] = {"citations": state.citations, "has_bibliography": state.has_bibliography}
    except Exception as exc:
        result["in_word"] = {"error": str(exc)}

    if not target.exists_on_disk:
        result["note"] = "This document has never been saved, so there is no file on disk."
        return result
    try:
        result["on_disk"] = verify.inspect(target.path).describe()
    except Exception as exc:
        result["on_disk"] = {"error": f"Could not read the file on disk: {exc}"}

    watch = verify.last_watch(target.path)
    if watch is not None:
        result["after_inserting"] = watch.describe()
    return result


def _save_and_verify(target: word.WordDocument, report: inword.InWordReport, refresh: bool) -> dict[str, Any]:
    """Save through Word, confirm the file on disk, and start the watch."""
    result: dict[str, Any] = {
        "document": target.name,
        "summary": report.summary(),
        "citations_created": report.citations_created,
        "sources_cited": report.sources_cited,
        "bibliography_added": report.bibliography_added,
        "style_set": report.style_set,
        "in_word": {"citations": report.citations_in_document},
    }
    if report.not_found:
        result["not_found"] = report.not_found
    if not report.citations_created:
        result["status"] = "failed" if report.not_found else "unchanged"
        return result

    problems = [] if report.ok else [report.summary()]

    if target.exists_on_disk or target.path.startswith(word.ONEDRIVE_PREFIX):
        started = time.time()
        word.save_document(target)
        state, linked = verify.wait_until_linked(target.path, report.citations_in_document, since=started - 2)
        result["on_disk"] = state.describe() if state else {"error": "Could not read the file."}
        result["on_disk"]["confirmed"] = linked
        if state is not None:
            verify.watch(target.path, state, report.citations_in_document)
            result["watch"] = (
                f"The file is watched for {verify.WATCH_SECONDS} seconds. "
                "word_documents reports any change, and warns if one loses citations."
            )
        if not linked:
            problems.append(
                "Word saved the document, but the file on disk does not show the new "
                "citations yet. If it is in OneDrive, it may still be syncing; "
                "call word_documents in a minute to check."
            )
    else:
        result["note"] = (
            "The document has never been saved, so the citations are only in Word. "
            "Save it in Word to keep them."
        )

    if refresh:
        try:
            result["refresh"] = word.refresh_citations(target)
        except Exception as exc:
            result["refresh"] = {"error": str(exc)}

    result["status"] = "failed" if problems else "ok"
    if problems:
        result["problems"] = problems
    return result


# Reading Word's state while another call moves the selection gives a torn
# read, so this read-only tool still takes the lock.
@tool(READ_ONLY, exclusive=True)
def word_documents(
    document: Annotated[
        str | None,
        Field(description="Report on one document by name or path. Omit to list every open document."),
    ] = None,
) -> dict[str, Any]:
    """List the Word documents that are open, with their citations in Word and on disk.

    `in_word` counts what Word holds now, including unsaved edits. `on_disk`
    counts the saved file, with its checksum. After citations go in,
    `after_inserting` reports whether the file changed in the following
    minute, and warns if a change lost citations.
    """
    if document:
        return _describe_document(word.find_document(document))
    return {"documents": [_describe_document(d) for d in word.list_documents()]}


@tool(ADDS)
def word_insert_citations(
    citations: Annotated[
        list[Insertion], Field(description="The citations to add, each placed after a phrase from the text.")
    ],
    document: Annotated[
        str | None, Field(description="Document name or path. Defaults to the one at the front.")
    ] = None,
    style: Annotated[
        str | None, Field(description="Citation style for a document that has none yet, such as 'nature'.")
    ] = None,
    library: Annotated[str | None, Field(description="Library for refs given as bare keys.")] = None,
    refresh: Annotated[bool, Field(description="Ask Zotero to format the citations afterwards.")] = True,
) -> dict[str, Any]:
    """Insert live Zotero citations into a document open in Word.

    Each citation goes in through Word, straight after the given phrase, as a
    real Zotero field. A bibliography field is added the first time. Word then
    saves the document itself, and the file on disk is checked, so AutoSave or
    a later save cannot bring back an older copy. Word's undo still works.

    Every phrase and every item is checked before anything changes: a phrase
    that is missing or appears more than once, or an item Zotero does not
    have, stops the whole call.
    """
    target = word.find_document(document)
    state = inword.read_state(target)
    placements = [
        inword.anchor_placement(state, item.after, _cited(item.sources, library), item.occurrence, item.space)
        for item in citations
    ]
    lookup = _lookup()
    for placement in placements:
        build_citation(placement.sources, lookup)  # raises for an unknown item
    report = inword.place_citations(target, placements, lookup, style_id=_style_id(style), before=state)
    return _save_and_verify(target, report, refresh)


@tool(READ_ONLY)
def word_citation_field(
    sources: Annotated[list[Source], Field(description="The items cited together, in order.")],
    library: Annotated[str | None, Field(description="Library for refs given as bare keys.")] = None,
    style: Annotated[
        str | None,
        Field(
            description="Also return the document properties that set this style, such as 'nature', for a document that has no Zotero style yet."
        ),
    ] = None,
    document: Annotated[
        str | None,
        Field(description="Path of the .docx being edited. The call refuses if Word has it open."),
    ] = None,
) -> dict[str, Any]:
    """Build a Zotero citation field to write into a .docx while Word is closed.

    This is the route for editing a manuscript's text and citations together:
    edit the .docx file and put each field's `ooxml` inside the `w:p` where the
    citation belongs. Returns the field as WordprocessingML runs, plus the
    field code and placeholder text. Opened in Word, Zotero's Refresh formats
    it. With `style`, `document_properties` lists the custom properties (name,
    value) that give a document its citation style.

    Only for files not open in Word: Word saves its own copy over an edit
    made on disk. Pass `document` to have that checked. To cite in a document
    that is open, use word_insert_citations.
    """
    if document and word.is_open_in_word(document):
        raise PermissionError(
            f"{document} is open in Word, so an edit to the file would be lost when Word saves. "
            "Close it in Word first, or cite with word_insert_citations."
        )
    lookup = _lookup()
    citation = build_citation(_cited(sources, library), lookup)
    result: dict[str, Any] = {
        "display_text": citation.display_text,
        "field_code": citation.code,
        "ooxml": citation.ooxml(),
        "bibliography_ooxml": "".join(etree.tostring(r, encoding="unicode") for r in bibliography_field()),
    }
    if lookup is offline_lookup:
        result["note"] = "Zotero is not reachable, so the field carries item URIs only."
    if style:
        result["document_properties"] = DocumentPreferences(style_id=_style_id(style)).chunks()
    return result


@tool(CHANGES)
def word_refresh_citations(
    document: Annotated[
        str | None, Field(description="Document name or path. Defaults to the one at the front.")
    ] = None,
) -> dict[str, Any]:
    """Ask Zotero to reformat the citations in a Word document.

    The same action as clicking Refresh in Word's Zotero tab. Zotero renumbers,
    reorders and restyles every citation and rebuilds the bibliography. Useful
    after editing an item in Zotero, or if a citation looks stale.
    """
    return word.refresh_citations(word.find_document(document))


@tool(CHANGES)
def word_set_citation_style(
    document: Annotated[
        str | None, Field(description="Document name or path. Defaults to the one at the front.")
    ] = None,
) -> dict[str, Any]:
    """Open Zotero's Document Preferences for a Word document, to change its style.

    Citation styling belongs to Zotero, so changing the style of a document
    that already has one opens Zotero's own dialog rather than editing its
    settings from here. Word comes to the front and the person chooses.
    """
    result = word.set_document_style(word.find_document(document))
    result["note"] = (
        "Zotero's Document Preferences dialog should be open in Word. "
        "Choose the style there; Zotero reformats the citations itself."
    )
    return result
