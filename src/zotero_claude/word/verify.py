"""Checking what actually reached the file on disk.

Word reporting success is not the same as the file being right. A document in
OneDrive is saved to the cloud first and reaches the local folder when OneDrive
syncs it back, and an older copy held somewhere can still be saved over a good
one. So after citations go in, the file itself is read: citations and a
checksum. It is then watched for a minute, and any change that loses citations
is reported the next time anyone asks.
"""

from __future__ import annotations

import hashlib
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

WATCH_SECONDS = 60
POLL_SECONDS = 2.0


@dataclass(frozen=True)
class FileState:
    """The citation state of a .docx on disk."""

    citations: int
    has_bibliography: bool
    sha256: str
    modified: float

    def describe(self) -> dict:
        return {
            "citations": self.citations,
            "has_bibliography": self.has_bibliography,
            "sha256": self.sha256,
            "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.modified)),
        }

    def is_linked(self, citations: int) -> bool:
        return self.citations >= citations


def inspect(path: str | Path) -> FileState:
    """Read a .docx and count what is in it. Raises OSError or BadZipFile."""
    path = Path(path)
    blob = path.read_bytes()
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if n.startswith("word/") and n.endswith(".xml")]
        text = "".join(archive.read(n).decode("utf-8", "replace") for n in names)
    return FileState(
        citations=text.count("ZOTERO_ITEM"),
        has_bibliography="ZOTERO_BIBL" in text,
        sha256=hashlib.sha256(blob).hexdigest(),
        modified=path.stat().st_mtime,
    )


def wait_until_linked(
    path: str | Path,
    citations: int,
    timeout: float = 30.0,
    since: float = 0.0,
) -> tuple[FileState | None, bool]:
    """Wait for the file to hold at least ``citations``.

    ``since`` ignores any version of the file older than that time, so a stale
    file that happens to look right is not taken as the save just made.
    """
    deadline = time.monotonic() + timeout
    state: FileState | None = None
    while True:
        try:
            state = inspect(path)
        except (OSError, zipfile.BadZipFile):
            state = None  # mid-write; try again
        if state and state.modified >= since and state.is_linked(citations):
            return state, True
        if time.monotonic() >= deadline:
            return state, False
        time.sleep(POLL_SECONDS)


@dataclass
class Watch:
    """A minute of watching a file after citations went in."""

    path: str
    baseline: FileState
    expected_citations: int
    started: float = field(default_factory=time.time)
    changes: list[dict] = field(default_factory=list)
    finished: bool = False

    @property
    def regressed(self) -> bool:
        return any(not c.get("still_linked", True) for c in self.changes)

    def describe(self) -> dict:
        result: dict = {
            "watched_since": time.strftime("%H:%M:%S", time.localtime(self.started)),
            "finished": self.finished,
            "changes": self.changes,
        }
        if self.regressed:
            result["warning"] = (
                "The file changed after the citations went in and lost some. "
                "Something saved an older copy over it. Check the document "
                "in Word before saving again."
            )
        elif self.changes:
            result["note"] = (
                "The file changed afterwards but still has its citations. That is "
                "expected after a Zotero refresh or an AutoSave."
            )
        return result


_watches: dict[str, Watch] = {}
_lock = threading.Lock()


def watch(path: str | Path, baseline: FileState, expected_citations: int) -> Watch:
    """Watch a file in the background for a minute, recording every change."""
    record = Watch(str(path), baseline, expected_citations)
    with _lock:
        _watches[str(path)] = record

    def run() -> None:
        last = baseline.sha256
        end = time.monotonic() + WATCH_SECONDS
        while time.monotonic() < end:
            time.sleep(POLL_SECONDS)
            try:
                state = inspect(path)
            except (OSError, zipfile.BadZipFile):
                continue
            if state.sha256 == last:
                continue
            last = state.sha256
            record.changes.append(
                {
                    "at": time.strftime("%H:%M:%S"),
                    "sha256": state.sha256,
                    "citations": state.citations,
                    "still_linked": state.is_linked(expected_citations),
                }
            )
        record.finished = True

    threading.Thread(target=run, name=f"watch {Path(path).name}", daemon=True).start()
    return record


def last_watch(path: str | Path) -> Watch | None:
    with _lock:
        return _watches.get(str(path))
