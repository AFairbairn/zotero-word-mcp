---
name: zotero-citing
description: Cite from a Zotero library while drafting in Microsoft Word, so that citations become live Zotero fields that renumber and restyle, and organise the library itself. Use whenever writing or editing a manuscript that needs references, when asked to find, read, file or copy papers in Zotero or its group libraries, or when citations in a Word document need fixing.
---

# Citing from Zotero while drafting

The `zotero` tools reach a Zotero library running on this machine, and put
real Zotero citation fields into Word documents.

## How citing works

Cite with `word_insert_citations`, in the document open in Word. For each
citation, give:

- `after`: a phrase copied exactly from the sentence the citation supports.
  The citation goes straight after it. Usually this is the end of the
  sentence before its full stop.
- `sources`: the items, each by the `ref` from a `zotero_search` result, such
  as `1234567/ABCD2345`.

```json
{"after": "is now widely used for monitoring birds",
 "sources": [{"ref": "1234567/ABCD2345"}, {"ref": "user/ABCD1234"}]}
```

The phrase must appear once in the document. If it appears more than once,
give a longer phrase. Every phrase is checked before anything changes.

The field goes in through Word, Word saves the document, and the result says
whether the file on disk has the citations (`status`, `on_disk`). Report a
`failed` status to the person. Do not say the citations are in.

Never edit the .docx of a document that is open in Word, with any tool or
script. Word saves its own copy over the change, and the edit is lost.

## Adding a page number or a comment

Each source takes `prefix`, `suffix`, `locator` (such as `p. 45`) and
`suppress_author`. Use `suppress_author` when the author is already named in
the sentence: "Gibb et al. (2019) showed".

For a superscript number style such as Nature, set `"space": false` on the
citation, so the number touches the word.

## Building a document with a script

For a .docx that a script writes, and that is not open in Word, call
`word_citation_field` with the sources. Put its `ooxml` inside the `w:p`
where the citation belongs, and `bibliography_ooxml` under the references
heading. Pass `style` once to get `document_properties`, the custom properties
that give a new document its citation style. Opened in Word, the document
needs only Zotero's Refresh.

## Finding the right paper

`zotero_search` covers every library at once. It searches titles, authors,
notes, tags and the text of PDFs, so a topic works as well as a title. Pass
`precise=true` to match only titles, creators and years.

Before citing a paper for a specific claim, check it actually supports that
claim. `zotero_read_pdf` returns the text, and `zotero_get_annotations` returns
the highlights the author already made, which is usually the faster route to
what matters in a paper they have read before.

Never cite a paper that has not been checked against the claim it is attached
to. If the library holds nothing suitable, say so rather than citing something
approximate.

## What citing does to the document

- Nothing is closed or reopened, and Word's undo history survives.
- Track changes is paused while the fields go in, so the citations are not
  shown as tracked insertions. It is switched back on afterwards.
- The first citation adds a bibliography field after a "References" heading,
  or at the end of the document.

`word_documents` shows what Word holds (`in_word`) and what the saved file
holds (`on_disk`). For a minute after citing, `after_inserting` reports any
change to the file, and warns if a change lost citations.

## Citation style

A document that already has a Zotero style keeps it. For a new document, pass
`style` to `word_insert_citations`, using a name from `zotero_list_styles`. Only
installed styles work: asking for anything else would make Zotero download and
permanently install it.

To change the style of a document that already has one, use
`word_set_citation_style`. That opens Zotero's own Document Preferences, where
the style is chosen. Zotero then reformats everything itself.

`word_refresh_citations` is the same as clicking Refresh in Word's Zotero tab,
and is worth running after editing an item in Zotero.

To show someone how a reference reads without touching a document, use
`zotero_cite`. It renders each item on its own, so in a numbered style every
entry shows as `1`; the real numbers belong to the document and Zotero assigns
them there. It is a preview, not a reference list.

## Changing the library

Writes go to the personal library unless the server is configured to allow
named group libraries too. Zotero may ask for permission the first time; the
person should choose "Always Allow".

- `zotero_add_item` adds an item from a DOI, or from `item_type`, `fields` and
  `creators` for one without a DOI. `zotero_attach_file` adds a PDF from a path
  or a direct link. `zotero_add_note` and `zotero_add_tags` add to an item.
- `zotero_update_item` corrects an existing item: pass the fields to change,
  by their Zotero names, and leave the rest out. To fix the authors, pass the
  whole `creators` list in order; it replaces the old one. Read the item with
  `zotero_get_item` first, and show the person the changes it returns. After
  fixing items cited in a document, run `word_refresh_citations`.
- `zotero_merge_items` merges duplicates as Zotero does. The duplicates go to
  the trash.

There is no tool for deleting anything, deliberately: deletion through this
route bypasses Zotero's trash and syncs to every device.

## Collections and group libraries

Every library, including shared group libraries, can be searched and read.
`zotero_list_collections` gives each collection's key, name and parent.

A collection holds items of its own library only. Within one library, use
`zotero_add_to_collection`, `zotero_remove_from_collection` and
`zotero_move_to_collection`. `zotero_create_collection` makes a new one, inside
another if `parent` is given.

To put a paper from My Library into a group's collection, use
`zotero_copy_to_library` with the group and the collection. That is what
dragging an item into a group does in Zotero: the group gets a copy with the
item's notes and PDFs, and the original stays where it is. Asked again, it
files the existing copy rather than making a second one. Group libraries are
shared, so say what will be copied where before doing it.

## When something fails

Almost every failure is one of three things, and the error text says which:

- Zotero is not running, or its local API is switched off. That setting is in
  Zotero, under Settings, Advanced.
- Word is not running, or the phrase given is not in the document.
- macOS has not been given permission to control Word, which it asks for once.
