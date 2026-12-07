"""Putting citations into a document that is open in Word, inside Word.

Editing the .docx on disk while Word has it open does not work. Word keeps its
own copy, and for a file in OneDrive that copy comes from the cloud, not from
the file on disk. Any later save, by AutoSave or by hand, writes Word's copy
back over the change. So an open document is changed only through Word: each
citation goes in after its phrase, and Word saves the result itself.

How a citation becomes a field, worked out against Word 16.114:

* A find on a range variable reports a match but does not move the variable,
  so the find runs on the selection, which does move.
* Word's find text is limited to 255 characters. The find uses the start of
  the phrase, then extends the selection to the full length and checks that
  the selection holds exactly the expected text before changing anything.
* An ADDIN field made directly has no visible result. So a QUOTE field is made
  first, which has one, and its code is then rewritten to Zotero's ADDIN code.
  Word then reports it as an ADDIN field, and Zotero refreshes it like its own.

Track changes is switched off while the fields go in, and restored after,
so a citation is not left as a tracked insertion.

Every script gets document names and text through ``argv``, never by quoting
them into the script source, so a quote mark in a file name cannot break or
change a script.
"""

from __future__ import annotations

import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .applescript import APP, WordDocument, run_script
from .citation import ItemLookup, build_citation, offline_lookup
from .docx_fields import BIBL_FIELD_CODE, DocumentPreferences
from .refs import Source

HEADING_RE = re.compile(
    r"^\s*(references|bibliography|works cited|literature cited|reference list)\s*:?\s*$",
    re.IGNORECASE,
)

RS = "\x1e"  # separates records
US = "\x1f"  # separates fields within a record

STORIES = {
    "main": "main text story",
    "footnotes": "footnotes story",
    "endnotes": "endnotes story",
}

# Characters of the phrase handed to Word's find. Word allows 255, and a
# caret is doubled when escaped, so half that is always safe.
FIND_PREFIX = 120

_STORY_SELECT = (
    "\n".join(
        f'''{"if" if i == 0 else "else if"} storyName is "{key}" then
\t\t\t\t\tset storyRange to get story range doc story type {story}'''
        for i, (key, story) in enumerate(STORIES.items())
    )
    + "\n\t\t\t\t\tend if"
)

# One record per citation, fields separated by US and records by RS:
#
#   story, find text, full text, occurrence, mode, display text, field code
#
# The find runs from the start of the story to the given occurrence of the
# find text. Mode "after" leaves the text alone and puts a space and the field
# straight after it. Mode "attach" does the same with no space, for
# superscript styles. Each record runs in its own try block, so an error in
# one is reported as not placed and the rest still go in.
#
# The case-sensitive comparison sits in a handler outside the tell block,
# because "case" is a Word property and does not parse inside it. Variables
# avoid names Word's dictionary claims, such as "records", "st" and "found":
# inside the tell block those resolve to Word properties, not variables.
CITATIONS_SCRIPT = f'''
on run argv
	set dataPath to item 1 of argv
	set docName to item 2 of argv
	set raw to read (POSIX file dataPath) as «class utf8»
	set saveTID to AppleScript's text item delimiters
	set AppleScript's text item delimiters to (ASCII character 30)
	set theRecords to text items of raw
	set AppleScript's text item delimiters to saveTID
	set doneCount to 0
	set failedTexts to {{}}
	tell application "{APP}"
		set doc to document docName
		activate object doc
		repeat with theRec in theRecords
			set AppleScript's text item delimiters to (ASCII character 31)
			set theParts to text items of theRec
			set AppleScript's text item delimiters to saveTID
			set isMatch to false
			try
			if (count of theParts) is 7 then
				set storyName to item 1 of theParts
				set findText to item 2 of theParts
				set fullText to item 3 of theParts
				set occurrence to (item 4 of theParts) as integer
				set theMode to item 5 of theParts
				set displayText to item 6 of theParts
				set codeText to item 7 of theParts
				{_STORY_SELECT}
				select (collapse range storyRange direction collapse start)
				repeat with i from 1 to occurrence
					if i > 1 then set selection start of selection to (selection end of selection)
					set theFound to execute find (find object of selection) find text findText match case true match whole word false match wildcards false match sounds like false match all word forms false find format false match forward true wrap find find stop
					if not theFound then exit repeat
				end repeat
				if theFound then
					set s to selection start of selection
					set selection end of selection to s + (length of fullText)
					set isMatch to my sameText(content of selection, fullText)
				end if
				if isMatch then
					set selection start of selection to (selection end of selection)
					if theMode is "after" then type text selection text " "
					set fld to create new field text range (text object of selection) field type field quote field text "\\"x\\"" preserve formatting false
					set content of field code of fld to codeText
					set content of result range of fld to displayText
					set doneCount to doneCount + 1
				end if
			end if
			on error
				set isMatch to false
			end try
			if not isMatch then set end of failedTexts to (item 3 of theParts)
		end repeat
		select (collapse range (get story range doc story type main text story) direction collapse start)
	end tell
	set AppleScript's text item delimiters to (ASCII character 30)
	set out to (doneCount as text) & (ASCII character 30) & (failedTexts as text)
	set AppleScript's text item delimiters to saveTID
	return out
end run

on sameText(a, b)
	considering case
		return (a as text) is (b as text)
	end considering
end sameText
'''

# Puts the bibliography in a new paragraph after the references heading, or at
# the end of the document when there is no heading. The heading has to be a
# whole paragraph, found with paragraph marks on both sides, so a table of
# contents line such as "References<tab>12" or a sentence starting
# "References to" is not taken for it.
BIBLIOGRAPHY_SCRIPT = f'''
on run argv
	set docName to item 1 of argv
	set headingText to item 2 of argv
	set codeText to item 3 of argv
	tell application "{APP}"
		set doc to document docName
		activate object doc
		set mainStory to get story range doc story type main text story
		set pos to -1
		if headingText is not "" then
			select (collapse range mainStory direction collapse start)
			if (execute find (find object of selection) find text ("^p" & headingText & "^p") match case true match whole word false match wildcards false find format false match forward true wrap find find stop) then
				set headingRange to text object of paragraph 2 of selection
				set pos to (end of content of headingRange) - 1
			end if
		end if
		if pos < 0 then
			set pos to (end of content of mainStory) - 1
		end if
		insert paragraph at (create range doc start pos end pos)
		set newPara to paragraph 1 of (create range doc start (pos + 1) end (pos + 1))
		try
			set style of newPara to "Bibliography"
		on error
			set style of newPara to style normal
		end try
		set fld to create new field text range (create range doc start (pos + 1) end (pos + 1)) field type field quote field text "\\"x\\"" preserve formatting false
		set content of field code of fld to codeText
		set content of result range of fld to "Bibliography"
		select (collapse range mainStory direction collapse start)
	end tell
end run
'''

PREFERENCES_SCRIPT = f'''
on run argv
	tell application "{APP}"
		set doc to document (item 1 of argv)
		repeat with i from 2 to (count of argv) by 2
			make new custom document property at doc with properties {{name:(item i of argv), value:(item (i + 1) of argv)}}
		end repeat
	end tell
end run
'''

# Everything the conversion needs to know, read in one round trip: the text of
# each story, the field codes in each, and the custom property names. Asking
# for the codes of every field at once returns missing values, so each field
# is read in turn.
_STATE_STORIES = "\n".join(
    f"""	set storyRange to get story range doc story type {story}
	set end of texts to (content of storyRange)
	set storyCodes to {{}}
	repeat with theField in (get every field of storyRange)
		set end of storyCodes to (content of field code of theField)
	end repeat
	set end of codes to storyCodes"""
    for story in STORIES.values()
)

STATE_SCRIPT = f'''
on run argv
	set saveTID to AppleScript's text item delimiters
	set texts to {{}}
	set codes to {{}}
	tell application "{APP}"
		set doc to document (item 1 of argv)
{_STATE_STORIES}
		set propNames to name of every custom document property of doc
	end tell
	set AppleScript's text item delimiters to (ASCII character 31)
	set flatCodes to {{}}
	repeat with storyCodes in codes
		set end of flatCodes to (storyCodes as text)
	end repeat
	set out to {{}}
	repeat with t in texts
		set end of out to (t as text)
	end repeat
	set end of out to (flatCodes as text)
	set end of out to (propNames as text)
	set AppleScript's text item delimiters to (ASCII character 30)
	set outText to out as text
	set AppleScript's text item delimiters to saveTID
	return outText
end run
'''


class InWordError(RuntimeError):
    """Word could not do the conversion."""


TRACKING_SCRIPT = f'''
on run argv
	tell application "{APP}"
		set doc to document (item 1 of argv)
		set was to track revisions of doc
		if (count of argv) > 1 then set track revisions of doc to ((item 2 of argv) is "true")
		return was
	end tell
end run
'''


@contextmanager
def changes_untracked(document: WordDocument):
    """Switch off track changes for the duration, restoring it afterwards."""
    tracking = run_script(TRACKING_SCRIPT, args=[document.name, "false"]).lower() == "true"
    try:
        yield
    finally:
        if tracking:
            run_script(TRACKING_SCRIPT, args=[document.name, "true"])


@dataclass
class DocumentState:
    """What is in an open document right now, as Word has it."""

    texts: dict[str, str]
    field_codes: list[str]
    property_names: list[str]

    @property
    def citations(self) -> int:
        return sum(1 for code in self.field_codes if "ZOTERO_ITEM" in code)

    @property
    def has_bibliography(self) -> bool:
        return any("ZOTERO_BIBL" in code for code in self.field_codes)

    @property
    def has_preferences(self) -> bool:
        return any(name.startswith("ZOTERO_PREF") for name in self.property_names)


def read_state(document: WordDocument) -> DocumentState:
    raw = run_script(STATE_SCRIPT, args=[document.name], timeout=60)
    parts = raw.split(RS)
    names = list(STORIES)
    if len(parts) < len(names) + 2:
        raise InWordError(f"Could not read {document.name!r} from Word.")
    texts = dict(zip(names, parts[: len(names)], strict=True))
    codes = [c for c in parts[len(names)].split(US) if c]
    props = [p for p in parts[len(names) + 1].split(US) if p]
    return DocumentState(texts=texts, field_codes=codes, property_names=props)


@dataclass
class Placement:
    """Where one citation goes, after which phrase, and what it cites."""

    story: str
    text: str
    sources: list[Source]
    occurrence: int = 1
    mode: str = "after"  # or "attach", for no space


@dataclass
class InWordReport:
    """What happened to an open document, read back from Word afterwards."""

    document: str
    citations_created: int = 0
    sources_cited: int = 0
    bibliography_added: bool = False
    style_set: str | None = None
    not_found: list[str] = field(default_factory=list)
    citations_in_document: int = 0

    @property
    def ok(self) -> bool:
        return not self.not_found

    def summary(self) -> str:
        if not (self.citations_created or self.not_found):
            return "No citations were given, so the document was left unchanged."
        parts = [
            f"Inserted {self.citations_created} citation"
            f"{'' if self.citations_created == 1 else 's'} "
            f"covering {self.sources_cited} source"
            f"{'' if self.sources_cited == 1 else 's'} inside Word."
        ]
        if self.not_found:
            parts.append(f"Could not place {len(self.not_found)}, listed in not_found.")
        if self.bibliography_added:
            parts.append("Added a bibliography field.")
        if self.style_set:
            parts.append(f"Set the citation style to {self.style_set}.")
        return " ".join(parts)


def _find_text(text: str) -> str:
    # In Word's find a caret starts a special character, and ^^ is a literal one.
    return text[:FIND_PREFIX].replace("^", "^^")


def _references_heading(text: str) -> str:
    """The text of a references heading in the main story, or ""."""
    # osascript hands back Word's paragraph marks as newlines.
    for line in text.splitlines():
        if HEADING_RE.match(line):
            return line
    return ""


def _prefix_starts(text: str, prefix: str) -> list[int]:
    """Where Word's find stops for ``prefix``: each search resumes at the end
    of the previous match, so matches never overlap."""
    starts, at = [], 0
    while (found := text.find(prefix, at)) >= 0:
        starts.append(found)
        at = found + len(prefix)
    return starts


def anchor_placement(
    state: DocumentState,
    anchor: str,
    sources: list[Source],
    occurrence: int | None = None,
    space: bool = True,
) -> Placement:
    """Place a citation straight after a phrase in the document.

    The phrase has to be unique unless ``occurrence`` says which one is meant,
    so a citation never lands next to the wrong sentence.
    """
    anchor = anchor.strip()
    if not anchor or "\n" in anchor or "\r" in anchor:
        raise InWordError("The anchor must be a phrase from within one paragraph.")

    hits = [
        (story, start)
        for story, text in state.texts.items()
        for start in (m for m in range(len(text)) if text.startswith(anchor, m))
    ]
    if not hits:
        raise InWordError(f"The phrase {anchor!r} is not in the document.")
    if occurrence is None and len(hits) > 1:
        raise InWordError(
            f"The phrase {anchor!r} appears {len(hits)} times. Give a longer phrase, "
            "or say which occurrence is meant."
        )
    index = (occurrence or 1) - 1
    if not 0 <= index < len(hits):
        raise InWordError(f"The phrase {anchor!r} appears only {len(hits)} times.")

    story, start = hits[index]
    starts = _prefix_starts(state.texts[story], anchor[:FIND_PREFIX])
    if start not in starts:
        raise InWordError(f"The phrase {anchor!r} overlaps itself; give a longer one.")
    mode = "after" if space else "attach"
    return Placement(story, anchor, sources, starts.index(start) + 1, mode)


def place_citations(
    document: WordDocument,
    placements: list[Placement],
    lookup: ItemLookup = offline_lookup,
    style_id: str | None = None,
    add_bibliography: bool = True,
    before: DocumentState | None = None,
) -> InWordReport:
    """Put Zotero fields into an open document, inside Word.

    Nothing is saved here. Word holds the result, and saving is the caller's
    choice. The counts in the report are read back from Word afterwards, not
    taken from what was attempted.
    """
    report = InWordReport(document=document.name)
    before = before or read_state(document)

    with changes_untracked(document):
        if placements:
            records = []
            for placement in placements:
                citation = build_citation(placement.sources, lookup)
                records.append(
                    US.join(
                        [
                            placement.story,
                            _find_text(placement.text),
                            placement.text,
                            str(placement.occurrence),
                            placement.mode,
                            citation.display_text,
                            citation.code,
                        ]
                    )
                )
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as handle:
                handle.write(RS.join(records))
                data_path = handle.name
            try:
                raw = run_script(
                    CITATIONS_SCRIPT,
                    args=[data_path, document.name],
                    timeout=60 + 3 * len(records),
                )
            finally:
                Path(data_path).unlink(missing_ok=True)

            done, _, failed = raw.partition(RS)
            report.citations_created = int(done or 0)
            report.not_found = [f for f in failed.split(RS) if f]
            placed = [p for p in placements if p.text not in report.not_found]
            report.sources_cited = sum(len(p.sources) for p in placed)

        if report.citations_created:
            if add_bibliography and not before.has_bibliography:
                run_script(
                    BIBLIOGRAPHY_SCRIPT,
                    args=[document.name, _references_heading(before.texts["main"]), BIBL_FIELD_CODE],
                )
                report.bibliography_added = True

            # Zotero's preferences are only written for a document that has
            # none, since an existing style is the author's choice.
            if style_id and not before.has_preferences:
                chunks = DocumentPreferences(style_id=style_id).chunks()
                run_script(
                    PREFERENCES_SCRIPT,
                    args=[document.name] + [value for pair in chunks for value in pair],
                )
                report.style_set = style_id

    report.citations_in_document = read_state(document).citations
    return report
