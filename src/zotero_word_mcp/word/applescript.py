"""Driving Microsoft Word and Zotero's Word integration on macOS.

Word is scripted through ``osascript`` rather than a Python AppleScript
binding. The bindings that exist are either unmaintained or wrap Scripting
Bridge, which is the fragile part of PyObjC, and a subprocess call is enough
for the handful of verbs needed here.

Two things about Word's scripting are worth knowing, because its dictionary is
misleading. ``posix full name`` really does exist on a document, so no Mac
path conversion is needed. And ``save`` and ``close`` are absent from the
published dictionary but work anyway, which was confirmed against Word
16.112.4 before this module was written.

Zotero's own Word integration is reached through the HTTP server Zotero runs
for its word processor plugins. Its ``document`` parameter is the Word
application path rather than a document: Zotero always acts on whatever
document is active. Targeting is therefore done by activating the document
first, which is what `refresh_citations` does.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import httpx

from ..config import settings as default_settings

APP = "Microsoft Word"
AGENT = "MacWord"


class WordError(RuntimeError):
    """Word could not be scripted, or refused the request."""


class WordNotRunning(WordError):
    pass


def run_script(script: str, timeout: float = 30.0, args: list[str] | None = None) -> str:
    """Run an AppleScript and return its output.

    ``args`` reach the script's ``on run argv`` handler. Passing text this way
    avoids quoting it into the script source.
    """
    if sys.platform != "darwin":
        raise WordError(
            "The Word tools need macOS, where Word can be scripted. The Zotero tools work anywhere."
        )
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script, *(args or [])],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise WordError("Word did not respond. It may be showing a dialog.") from exc

    if result.returncode != 0:
        message = result.stderr.strip()
        if "Application isn’t running" in message or "isn't running" in message:
            raise WordNotRunning("Microsoft Word is not running.")
        if "Not authorized" in message or "-1743" in message:
            raise WordError(
                "macOS has not granted permission to control Word. "
                "Allow it under System Settings, Privacy & Security, Automation."
            )
        raise WordError(message or "Word returned an error.")

    return result.stdout.strip()


def is_running() -> bool:
    out = run_script(
        'tell application "System Events" to return (name of processes) contains "Microsoft Word"'
    )
    return out.lower() == "true"


@dataclass(frozen=True)
class WordDocument:
    name: str
    path: str
    saved: bool

    @property
    def exists_on_disk(self) -> bool:
        return bool(self.path) and Path(self.path).exists()

    def describe(self) -> dict:
        return {
            "name": self.name,
            "path": self.path,
            "has_unsaved_changes": not self.saved,
        }


# Word's dialect rejects `repeat with d in documents`, so each property is
# fetched as a flat list and the three are zipped together. A document name can
# contain a comma, so the lists are joined on a delimiter that cannot appear in
# a filename rather than AppleScript's default.
DELIMITER = "\x1f"

LIST_SCRIPT = f'''
tell application "{APP}"
    set saveTID to AppleScript's text item delimiters
    set AppleScript's text item delimiters to "{DELIMITER}"
    set theNames to (name of every document) as text
    set thePaths to (posix full name of every document) as text
    set theSaved to (saved of every document) as text
    set AppleScript's text item delimiters to saveTID
    return theNames & "\\n" & thePaths & "\\n" & theSaved
end tell
'''


# Word reports a document opened from a synced OneDrive folder by its web
# address, for example "https://d.docs.live.net/<id>/Manuscripts/x.docx",
# not by the file on disk. The synced copy lives under
# ~/Library/CloudStorage/OneDrive-<account>/ with the same relative path,
# so the address is mapped back to that file when it exists.
ONEDRIVE_PREFIX = "https://d.docs.live.net/"
CLOUD_STORAGE = Path.home() / "Library" / "CloudStorage"


def local_path(path: str, cloud_storage: Path = CLOUD_STORAGE) -> str:
    """The file on disk behind a path Word reports, or the path unchanged."""
    if not path.startswith(ONEDRIVE_PREFIX):
        return path
    rest = unquote(path[len(ONEDRIVE_PREFIX) :])
    relative = rest.split("/", 1)[1] if "/" in rest else ""  # drop the account id
    if not relative or not cloud_storage.is_dir():
        return path
    for account in sorted(cloud_storage.glob("OneDrive*")):
        candidate = account / relative
        if candidate.exists():
            return str(candidate)
    return path


def is_open_in_word(path: str) -> bool:
    """Whether Word has this file open, so that editing it on disk would be lost.

    Word keeps a lock file named ``~$`` plus the file name, with the first two
    characters dropped from a longer name, beside every document it has open,
    on macOS and Windows alike. On macOS the open documents are also asked for.
    """
    file = Path(path).expanduser()
    for lock in (f"~${file.name}", f"~${file.name[2:]}"):
        if (file.parent / lock).exists():
            return True
    if sys.platform != "darwin":
        return False
    try:
        if not is_running():
            return False
        target = file.resolve()
        return any(Path(d.path).resolve() == target for d in list_documents() if d.exists_on_disk)
    except WordError:
        return False


def list_documents() -> list[WordDocument]:
    """Every document currently open in Word."""
    raw = run_script(LIST_SCRIPT)
    lines = raw.split("\n")
    if len(lines) < 3 or not lines[0]:
        return []

    names = lines[0].split(DELIMITER)
    paths = lines[1].split(DELIMITER)
    saved = lines[2].split(DELIMITER)

    documents = []
    for index, name in enumerate(names):
        documents.append(
            WordDocument(
                name=name,
                path=local_path(paths[index]) if index < len(paths) else "",
                saved=(saved[index].strip().lower() == "true") if index < len(saved) else False,
            )
        )
    return documents


def active_document() -> WordDocument | None:
    documents = list_documents()
    if not documents:
        return None
    name = run_script(f'tell application "{APP}" to return name of active document')
    for document in documents:
        if document.name == name:
            return document
    return documents[0]


def find_document(target: str | None) -> WordDocument:
    """Resolve a document by name or path, defaulting to the active one."""
    documents = list_documents()
    if not documents:
        raise WordError("No documents are open in Word.")

    if not target:
        current = active_document()
        if current is None:
            raise WordError("No documents are open in Word.")
        return current

    wanted = str(target)
    names = ", ".join(d.name for d in documents)
    exact = [d for d in documents if d.name == wanted or d.path == wanted]
    partial = [d for d in documents if wanted.lower() in d.name.lower()]
    for matches in (exact, partial):
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise WordError(
                f"{target!r} matches more than one open document ({', '.join(d.name for d in matches)}). "
                "Give the full name or path."
            )
    raise WordError(f"No open document matches {target!r}. Open documents: {names}")


SAVE_SCRIPT = f'''
on run argv
	tell application "{APP}" to save document (item 1 of argv)
end run
'''

ACTIVATE_SCRIPT = f'''
on run argv
	tell application "{APP}"
		activate
		activate object document (item 1 of argv)
	end tell
end run
'''


def save_document(document: WordDocument) -> None:
    run_script(SAVE_SCRIPT, args=[document.name])


def activate_document(document: WordDocument) -> None:
    """Bring a document to the front, which is how Zotero is pointed at it."""
    run_script(ACTIVATE_SCRIPT, args=[document.name])


def integration_command(document: WordDocument, command: str, timeout: float = 20.0) -> dict:
    """Run one of Zotero's word processor commands against a document.

    Zotero acts on Word's active document and ignores the document named in the
    request, so the document is brought to the front first and its identity
    confirmed. A success response only means the request was accepted: Zotero
    runs the command afterwards, so the outcome has to be checked separately.
    """
    activate_document(document)

    current = active_document()
    if current is None or current.name != document.name:
        raise WordError(
            f"Could not bring {document.name!r} to the front, so Zotero would have "
            "acted on the wrong document."
        )

    url = f"{default_settings.api_base}/integration/macWordCommand"
    try:
        response = httpx.get(
            url,
            params={
                "agent": AGENT,
                "command": command,
                "document": _word_app_path(),
            },
            timeout=timeout,
            trust_env=False,
        )
    except httpx.HTTPError as exc:
        raise WordError(f"Could not reach Zotero's integration server: {exc}") from exc

    return {
        "accepted": response.status_code == 200,
        "status": response.status_code,
        "command": command,
        "document": document.name,
    }


def _word_app_path() -> str:
    """Where Word is installed, which Zotero's Word command expects."""
    try:
        return run_script(f'POSIX path of (path to application "{APP}")').strip().rstrip("/")
    except WordError:
        return "/Applications/Microsoft Word.app"


def set_document_style(document: WordDocument, timeout: float = 20.0) -> dict:
    """Open Zotero's own Document Preferences for a document.

    Zotero owns citation styling, so changing the style of a document that
    already has one is handed to Zotero's dialog rather than done by editing
    its settings here.
    """
    return integration_command(document, "setDocPrefs", timeout)


def refresh_citations(document: WordDocument, timeout: float = 20.0) -> dict:
    """Ask Zotero to refresh the citations in a document.

    A success response only means the request was accepted: Zotero runs the
    refresh afterwards, so the result has to be checked separately.
    """
    return integration_command(document, "refresh", timeout)
