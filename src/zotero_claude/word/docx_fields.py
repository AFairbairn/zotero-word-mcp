"""Building the Word XML that Zotero recognises as a citation.

A Zotero citation in a .docx is a complex Word field, five runs in sequence::

    <w:r><w:fldChar w:fldCharType="begin"/></w:r>
    <w:r><w:instrText xml:space="preserve"> ADDIN ZOTERO_ITEM CSL_CITATION {...} </w:instrText></w:r>
    <w:r><w:fldChar w:fldCharType="separate"/></w:r>
    <w:r><w:t>(Smith, 2020)</w:t></w:r>
    <w:r><w:fldChar w:fldCharType="end"/></w:r>

Details that are not negotiable, each checked against Zotero's own source or a
manuscript Zotero produced:

* The space before ``ADDIN`` is part of what Zotero matches on. Its word
  processor plugins search for the literal ``" ADDIN ZOTERO_"``, so a field
  written without that leading space is invisible to Zotero.
* ``xml:space="preserve"`` on the ``instrText``, or the surrounding spaces are
  liable to be dropped.
* The ``separate`` character and the result runs after it are required. Zotero
  reads and rewrites the text between ``separate`` and ``end``, so a field
  without them gives it nowhere to put the formatted citation.
* ``properties.plainCitation`` is either omitted or exactly the field's
  visible text. Zotero compares the two and warns "you have modified this
  citation" on a mismatch. `citation_field` omits it; `citation.Citation`
  sets it to the placeholder it writes.

What goes inside ``citationItems`` is decided in `citation.build_citation`.
"""

from __future__ import annotations

import json
import random
import string
from dataclasses import dataclass

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
W = f"{{{W_NS}}}"

CSL_SCHEMA = "https://github.com/citation-style-language/schema/raw/master/csl-citation.json"

ITEM_FIELD_PREFIX = " ADDIN ZOTERO_ITEM CSL_CITATION "
BIBL_FIELD_CODE = ' ADDIN ZOTERO_BIBL {"uncited":[],"omitted":[],"custom":[]} CSL_BIBLIOGRAPHY '

# Word truncates a custom document property at 255 characters, so Zotero splits
# its preferences across ZOTERO_PREF_1, ZOTERO_PREF_2 and so on.
MAX_PROPERTY_LENGTH = 255
PREFS_PROPERTY = "ZOTERO_PREF"

_ID_ALPHABET = string.ascii_letters + string.digits


def random_citation_id() -> str:
    """An 8-character id, matching the length and alphabet Zotero uses.

    Zotero regenerates any id that is missing or duplicated within a document,
    so a collision is self-healing, but it also marks the citation as new and
    causes extra work on refresh.
    """
    return "".join(random.choices(_ID_ALPHABET, k=8))


def _element(tag: str, **attrs: str) -> etree._Element:
    el = etree.Element(W + tag)
    for name, value in attrs.items():
        el.set(W + name, value)
    return el


def _run(rpr: etree._Element | None = None) -> etree._Element:
    run = _element("r")
    if rpr is not None:
        run.append(_copy(rpr))
    return run


def _copy(el: etree._Element) -> etree._Element:
    return etree.fromstring(etree.tostring(el))


def _field_char(kind: str, rpr: etree._Element | None = None) -> etree._Element:
    run = _run(rpr)
    run.append(_element("fldChar", fldCharType=kind))
    return run


def _instr_text(code: str, rpr: etree._Element | None = None) -> etree._Element:
    run = _run(rpr)
    instr = _element("instrText")
    instr.set(f"{{{XML_NS}}}space", "preserve")
    instr.text = code
    run.append(instr)
    return run


def _text_run(text: str, rpr: etree._Element | None = None) -> etree._Element:
    run = _run(rpr)
    node = _element("t")
    node.set(f"{{{XML_NS}}}space", "preserve")
    node.text = text
    run.append(node)
    return run


def field_runs(
    code: str,
    display_text: str,
    rpr: etree._Element | None = None,
) -> list[etree._Element]:
    """The five runs making up one complex Word field.

    ``rpr`` is the run properties of the text being replaced, copied onto every
    run so the field inherits the formatting of its surroundings.
    """
    return [
        _field_char("begin", rpr),
        _instr_text(code, rpr),
        _field_char("separate", rpr),
        _text_run(display_text, rpr),
        _field_char("end", rpr),
    ]


def citation_code(citation_data: dict) -> str:
    """The field code for a citation, JSON compact as Zotero writes it."""
    payload = json.dumps(citation_data, separators=(",", ":"), ensure_ascii=False)
    return f"{ITEM_FIELD_PREFIX}{payload} "


def build_citation_data(citation_items: list[dict], citation_id: str | None = None) -> dict:
    """Assemble the CSL citation object that goes inside the field code."""
    return {
        "citationID": citation_id or random_citation_id(),
        "properties": {"noteIndex": 0},
        "citationItems": citation_items,
        "schema": CSL_SCHEMA,
    }


def citation_field(
    citation_items: list[dict],
    display_text: str,
    rpr: etree._Element | None = None,
    citation_id: str | None = None,
) -> list[etree._Element]:
    """Build the runs for one citation field."""
    data = build_citation_data(citation_items, citation_id)
    return field_runs(citation_code(data), display_text, rpr)


def bibliography_field(
    display_text: str = "Bibliography",
    rpr: etree._Element | None = None,
) -> list[etree._Element]:
    """Build the runs for the bibliography field."""
    return field_runs(BIBL_FIELD_CODE, display_text, rpr)


@dataclass(frozen=True)
class DocumentPreferences:
    """Zotero's per-document settings, stored as custom document properties."""

    style_id: str
    has_bibliography: bool = True
    bibliography_style_has_been_set: bool = True
    session_id: str = ""
    locale: str = ""

    def __post_init__(self) -> None:
        # Fixing the session id at construction keeps serialize() stable, so
        # writing the preferences twice does not produce two different blobs.
        if not self.session_id:
            object.__setattr__(self, "session_id", random_citation_id())

    def serialize(self) -> str:
        """Render the preferences blob.

        Format version 3, which is what current Zotero writes for Word. The
        field type must be ``Field``; ``ReferenceMark`` is the LibreOffice form
        and makes Zotero report a field type mismatch.
        """
        style_attrs = (
            f'id="{self.style_id}" '
            f'hasBibliography="{1 if self.has_bibliography else 0}" '
            f'bibliographyStyleHasBeenSet="{1 if self.bibliography_style_has_been_set else 0}"'
        )
        locale = f' locale="{self.locale}"' if self.locale else ""
        return (
            '<data data-version="3" zotero-version="7.0.0">'
            f'<session id="{self.session_id}"/>'
            f"<style {style_attrs}{locale}/>"
            '<prefs><pref name="fieldType" value="Field"/></prefs>'
            "</data>"
        )

    def chunks(self) -> list[tuple[str, str]]:
        """Split into ``(property name, value)`` pairs at Word's length limit.

        Zotero numbers these from 1 and reads them back until one is missing, so
        the sequence must have no gaps.
        """
        blob = self.serialize()
        parts = [blob[i : i + MAX_PROPERTY_LENGTH] for i in range(0, len(blob), MAX_PROPERTY_LENGTH)]
        return [(f"{PREFS_PROPERTY}_{i + 1}", part) for i, part in enumerate(parts)]
