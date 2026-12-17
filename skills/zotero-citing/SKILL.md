---
name: zotero-citing
description: Cite from a Zotero library while drafting in Microsoft Word, so that citations become live Zotero fields that renumber and restyle, and organise the library itself. Use whenever writing or editing a manuscript that needs references, when asked to find, read, file or copy papers in Zotero or its group libraries, or when citations in a Word document need fixing.
---

# Citing from Zotero while drafting

The `zotero` tools reach a Zotero library running on this machine, and put
real Zotero citation fields into Word documents.

## Two ways to cite

Pick the way by whether the document is open in Word.

- **Word closed: write text and citations together.** Edit the .docx file
  itself, and put in the fields from `word_citation_field`. Use this when
  drafting or rewriting a manuscript.
- **Document open in Word: add citations to text already there.** Call
  `word_insert_citations`. Use this when the person is working in the
  document and wants citations added.

Never edit the .docx of a document that is open in Word, with any tool or
script. Word saves its own copy over the change, and the edit is lost. If the
person has the document open and wants text changed, ask them to close it.

Each citation names its items by the `ref` from a `zotero_search` result,
such as `1234567/ABCD2345`. Each item takes `prefix`, `suffix`, `locator`
(such as `p. 45`) and `suppress_author`. Use `suppress_author` when the
author is already named in the sentence: "Gibb et al. (2019) showed".

## With Word closed

Call `word_citation_field` with the sources, and pass the file being edited
as `document`. The call refuses if Word has that file open. Put the returned
`ooxml` inside the `w:p` where the citation belongs, straight after the text
it supports, with a space before it unless the style is a superscript number
style such as Nature.

If the document has no references field yet, put `bibliography_ooxml` in a
paragraph of its own under the references heading. A document has one
bibliography field. Do not add a second.

If the document has never had a Zotero citation, pass `style` once and add the
returned `document_properties` to the file's custom properties
(`docProps/custom.xml`), so Zotero knows the style. A document that already
has Zotero citations already has its style. Leave it.

Opened in Word, the document needs only Zotero's Refresh, which the person
can run from Word's Zotero tab, or `word_refresh_citations` once it is open.

## With the document open in Word

For each citation, give:

- `after`: a phrase copied exactly from the sentence the citation supports.
  The citation goes straight after it. Usually this is the end of the
  sentence before its full stop.
- `sources`: the items.

```json
{"after": "is now widely used for monitoring birds",
 "sources": [{"ref": "1234567/ABCD2345"}, {"ref": "user/ABCD1234", "locator": "p. 4"}]}
```

The phrase must appear once in the document. If it appears more than once,
give a longer phrase. Every phrase and item is checked before anything
changes. For a superscript number style, set `"space": false` on the citation.

The field goes in through Word, Word saves the document, and the result says
whether the file on disk has the citations (`status`, `on_disk`). Report a
`failed` status to the person. Do not say the citations are in.

While it works, Word comes to the front and the cursor moves. Nothing is
closed or reopened, and Word's undo history survives. Track changes is paused
while the fields go in and switched back on afterwards. The first citation
adds a bibliography field after a "References" heading, or at the end.

`word_documents` shows what Word holds (`in_word`) and what the saved file
holds (`on_disk`). For a minute after citing, `after_inserting` reports any
change to the file, and warns if a change lost citations.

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
