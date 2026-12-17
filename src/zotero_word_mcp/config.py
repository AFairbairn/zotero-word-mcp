"""Settings, all overridable by environment variable.

Nothing here is specific to one person's library. Libraries are discovered from
the running Zotero, and every default is chosen so the server does something
sensible on a machine it has never seen.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_API_BASE = "http://127.0.0.1:23119"

# Zotero falls back to Chicago when no style is named, which surprises people.
# Naming a style explicitly on every request avoids that, so a default is set
# here rather than left to Zotero.
DEFAULT_STYLE = "http://www.zotero.org/styles/apa"

# Zotero installs a style it does not have when one is requested, which means a
# typo can permanently add a style to someone's library and costs a network
# round trip. Requests are checked against the installed list first.
APP_NAME = "zotero-word-mcp"


def find_data_dir() -> str:
    """Locate Zotero's data directory.

    Zotero records a custom location in its profile preferences, so that is
    checked before falling back to the default beside the user's home
    directory. The directory holds the CSL styles and the attachment storage.
    """
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    candidates = (
        home / "Library" / "Application Support" / "Zotero" / "Profiles",  # macOS
        appdata / "Zotero" / "Zotero" / "Profiles",  # Windows
        home / ".zotero" / "zotero",  # Linux
    )
    profiles = next((c for c in candidates if c.is_dir()), None)

    for prefs in profiles.glob("*/prefs.js") if profiles else []:
        try:
            text = prefs.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r'user_pref\("extensions\.zotero\.dataDir",\s*"(.*?)"\)', text)
        if match:
            # prefs.js holds a JavaScript string, so a Windows path has its
            # backslashes doubled.
            return json.loads(f'"{match.group(1)}"')

    return str(Path.home() / "Zotero")


def _number(name: str, default: float) -> float:
    """A positive number from the environment, or the default if it is unset or not one."""
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        return default
    return value if value > 0 else default


def _list(name: str) -> list[str]:
    raw = os.environ.get(name, "")
    return [part.strip() for part in raw.split(",") if part.strip()]


@dataclass(frozen=True)
class Settings:
    """How this server should behave on this machine."""

    api_base: str = DEFAULT_API_BASE
    default_style: str = DEFAULT_STYLE
    app_name: str = APP_NAME

    # Where Zotero keeps its styles and attachment storage.
    data_dir: str = ""

    # Which libraries writes may touch. "user" means the personal library only,
    # which is the default because group libraries are shared with colleagues
    # and a mistake there is visible to other people. "all" allows any library
    # Zotero can edit. write_libraries also allows groups by id or by name,
    # such as "Lab Papers", so nobody has to look an id up.
    write_scope: str = "user"
    write_libraries: tuple[str, ...] = ()

    request_timeout: float = 30.0

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            api_base=os.environ.get("ZOTERO_WORD_MCP_API_BASE", DEFAULT_API_BASE).rstrip("/"),
            data_dir=os.environ.get("ZOTERO_WORD_MCP_DATA_DIR") or find_data_dir(),
            default_style=os.environ.get("ZOTERO_WORD_MCP_STYLE", DEFAULT_STYLE),
            app_name=os.environ.get("ZOTERO_WORD_MCP_APP_NAME", APP_NAME),
            write_scope=os.environ.get("ZOTERO_WORD_MCP_WRITE_SCOPE", "user").strip().lower(),
            write_libraries=tuple(_list("ZOTERO_WORD_MCP_WRITE_LIBRARIES")),
            request_timeout=_number("ZOTERO_WORD_MCP_TIMEOUT", 30.0),
        )

    def may_write_to(self, library_type: str, library_id: str, name: str = "") -> bool:
        if self.write_scope == "none":
            return False
        if self.write_scope == "all" or library_type == "user":
            return True
        allowed = {entry.casefold() for entry in self.write_libraries}
        return str(library_id) in allowed or (bool(name) and name.strip().casefold() in allowed)

    def write_scope_description(self) -> str:
        if self.write_scope == "none":
            return "no library"
        if self.write_scope == "all":
            return "any library you can edit"
        if self.write_libraries:
            return "your personal library and " + ", ".join(self.write_libraries)
        return "your personal library only"


settings = Settings.from_env()
