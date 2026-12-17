# zotero-word-mcp

An MCP server that puts live Zotero citations into Microsoft Word documents,
and gives Claude, or another AI app that supports MCP, access to the Zotero
library on your computer, including shared group libraries. The citations
renumber and restyle like ones you added with Zotero's Word plugin.

Other Zotero MCP servers search and edit a library. This one also puts real
Zotero citation fields into Word documents, either into the .docx while Word
is closed or into a document open in Word.

> **This project is vibecoded.** Claude wrote the code, directed and tested by
> a researcher, not a professional software developer. It has automated tests
> and was checked against a real Zotero library and real Word documents, but
> it has not had an independent code review. Keep a backup of documents you
> use it on, and check its changes to your library.

It runs on your machine and talks to the Zotero app over Zotero's local API.
No Zotero account, API key or sync is needed. Two features reach the
internet: adding an item by DOI asks doi.org for its metadata, and attaching a
file from a URL downloads that URL.

This is an independent project. It is not made or endorsed by the Zotero
project or by Anthropic.

## What it does

- **Search and read.** Search every library at once, including group
  libraries, by title, author, topic, tag or the text inside PDFs. Read a
  paper's text, its notes, and the highlights already made on it. Run Zotero's
  saved searches.
- **Organise.** File items into collections, take them out, move them between
  collections, and create collections. Copy an item, with its notes and PDFs,
  from one library into another, such as from My Library into a group's
  collection, the way Zotero's drag and drop does.
- **Edit.** Add items from a DOI, or from metadata for items without one.
  Correct metadata and item types, add notes and tags, remove tags, attach PDFs
  from a file or a URL, and merge duplicates.
- **Cite in Word, with Word closed.** Claude writes or edits a manuscript's
  text and citations together in the .docx file. `word_citation_field` gives
  each citation as a real Zotero field, so the file opens in Word ready for
  Zotero's Refresh. It refuses if the file is open in Word.
- **Cite in Word, with the document open.** Claude names a phrase and the
  items that support it, and a real Zotero field goes in after the phrase,
  through Word. The first citation also adds a bibliography field.
- **Format.** Render citations and bibliographies in any style Zotero has
  installed.

## Requirements

- Zotero 7 or later, running. Zotero 10 or later for anything that changes the
  library.
- Zotero's local API switched on: **Settings, Advanced, "Allow other
  applications on this computer to communicate with Zotero"**. Nothing works
  without this.
- Python 3.11 or later, and [uv](https://docs.astral.sh/uv/).
- The Zotero tools work on macOS, Windows and Linux. The tests run on all
  three.
- Citing in a document open in Word needs macOS, Microsoft Word, and Zotero's
  Word plugin. Citing with Word closed works on any system.

## Install

```bash
git clone https://github.com/AFairbairn/zotero-word-mcp.git
cd zotero-word-mcp
uv sync
```

Claude Desktop, in `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "zotero": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/zotero-word-mcp", "zotero-word-mcp"]
    }
  }
}
```

Claude Code:

```bash
claude mcp add --scope user zotero -- uv run --directory /path/to/zotero-word-mcp zotero-word-mcp
```

Copy `skills/zotero-citing` into your skills directory to teach Claude the
citing and filing workflow.

The first time Claude changes the library, Zotero asks whether to allow it.
Choose **Always Allow**. Otherwise Zotero asks again for every change.

## Group libraries

Claude can read every group library you belong to. It can only change your
personal library until you allow more, because a group library is shared and
a change there is visible to everyone in the group.

To allow particular groups, list them by name in
`ZOTERO_WORD_MCP_WRITE_LIBRARIES`, separated by commas. Group ids work too.
`zotero_status` lists your groups and shows which ones Claude can change.

```json
"env": { "ZOTERO_WORD_MCP_WRITE_LIBRARIES": "Lab Papers, Reading Group" }
```

To allow every group you can edit, set `ZOTERO_WORD_MCP_WRITE_SCOPE` to `all`.

## Settings

All optional, set as environment variables.

| Variable | Default | Meaning |
|---|---|---|
| `ZOTERO_WORD_MCP_STYLE` | `apa` | Citation style for new documents, by name or style id |
| `ZOTERO_WORD_MCP_WRITE_SCOPE` | `user` | `user` (personal library), `all` (every library you can edit), or `none` |
| `ZOTERO_WORD_MCP_WRITE_LIBRARIES` | none | Group names or ids, separated by commas, that may also be changed |
| `ZOTERO_WORD_MCP_DATA_DIR` | found automatically | Zotero's data directory |
| `ZOTERO_WORD_MCP_API_BASE` | `http://127.0.0.1:23119` | Where Zotero listens |
| `ZOTERO_WORD_MCP_TIMEOUT` | `30` | Seconds to wait for Zotero |
| `ZOTERO_WORD_MCP_APP_NAME` | `zotero-word-mcp` | The name Zotero shows when it asks for permission |

## Tools

| Tool | What it does |
|---|---|
| `zotero_status` | Checks Zotero is reachable and lists the libraries |
| `zotero_search` | Searches one library or all of them |
| `zotero_list_collections`, `zotero_saved_searches` | Lists collections; lists or runs saved searches |
| `zotero_get_item`, `zotero_get_notes`, `zotero_get_annotations`, `zotero_read_pdf` | Reads an item, its notes, its highlights, its PDF text |
| `zotero_list_styles`, `zotero_cite` | Lists installed styles; renders citations and a reference list |
| `zotero_add_item`, `zotero_update_item`, `zotero_attach_file`, `zotero_merge_items` | Adds, corrects, attaches to and merges items |
| `zotero_add_note`, `zotero_add_tags`, `zotero_remove_tags` | Notes and tags |
| `zotero_add_to_collection`, `zotero_remove_from_collection`, `zotero_move_to_collection`, `zotero_create_collection` | Collections within one library |
| `zotero_copy_to_library` | Copies an item with its notes and PDFs into another library |
| `word_documents` | Lists open Word documents and their citations |
| `word_insert_citations` | Inserts citations into an open document |
| `word_citation_field` | Builds a citation field for a script-generated .docx |
| `word_refresh_citations`, `word_set_citation_style` | Runs Zotero's Refresh; opens Zotero's Document Preferences |

Every tool that takes an item `key` also accepts the `ref` a search result
gives, such as `1234567/ABCD2345`.

## What it will not do

There is no tool for deleting anything. Deletion through the local API erases
items outright rather than moving them to the trash, and it syncs to every
device. `zotero_merge_items` moves the duplicates it merges to the trash,
where they can be restored.

`zotero_copy_to_library` leaves the original in place. Linked files and PDF
highlights are not copied.

## How the Word citing works

With Word closed, the citations are ordinary Zotero fields written into the
.docx. Nothing else is needed: Word opens the file as normal, and Zotero's
Refresh formats the citations and builds the reference list.

A document open in Word is changed only through Word. Word keeps its own copy
of an open document, and for a file in OneDrive that copy comes from the
cloud. An edit made to the file on disk is lost the next time Word saves,
whether AutoSave or a person does the save. So the server finds the phrase in
Word and puts the field there. Word then saves the document itself.

After saving, the server reads the file on disk and reports its citations and
checksum. If the file does not show the new citations, the call reports
failure. It then watches the file for a minute, and `word_documents` warns if
a later change lost citations.

The document is never closed or reopened, so Word's undo history survives.

Each field carries the item's Zotero URI and its CSL data from your library.
The placeholder text, such as `(Smith et al., 2022)`, is also stored as the
field's `plainCitation`, so Zotero reformats it on refresh without asking
whether you edited it. Zotero does the formatting, numbering and ordering.

## Security

The server runs locally and listens on no port unless you start it with
`--transport http`. If you do, put authentication in front of it. Installing
it gives Claude read access to your whole library and the PDFs in it.

`zotero_attach_file` attaches only document, image, data and media files, and
refuses anything in a hidden file or folder such as `~/.ssh`. Downloads stop
at 200 MB.

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## Licence

MIT.
