"""Talking to the Zotero desktop app over its local HTTP API.

Zotero 7 added a read-only local API and Zotero 10 made it writable. It is far
better suited to this job than the web API: no rate limits, no sync
requirement, it reaches attachments on disk, and it will render citations and
bibliographies with Zotero's own citeproc engine, so this package never has to
implement a citation style.

`pyzotero` does the heavy lifting for ordinary requests, including the write
authorisation handshake and the redirect to a ``file://`` URL that attachment
downloads return. A few endpoints it does not wrap, such as executing a saved
search, are called directly.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from pyzotero.zotero import Zotero

from ..config import Settings
from ..config import settings as default_settings


class ZoteroUnavailable(RuntimeError):
    """Zotero is not reachable, or its local API has not been switched on."""


# Names that mean the personal library in a tool argument or a ref.
USER_ALIASES = {"user", "my", "mine", "0"}


class WriteNotPermitted(PermissionError):
    """A write was attempted against a library outside the configured scope."""


LOCAL_API_DISABLED_HELP = (
    "Zotero's local API is switched off, so the library cannot be read.\n\n"
    "In Zotero, open Settings, choose Advanced, and tick "
    '"Allow other applications on this computer to communicate with Zotero". '
    "No restart is needed."
)

ZOTERO_NOT_RUNNING_HELP = "Zotero does not appear to be running. Start the Zotero desktop app and try again."


@dataclass(frozen=True)
class Library:
    """One library the running Zotero can see."""

    library_type: str  # "user" or "group"
    library_id: str
    name: str

    @property
    def key(self) -> str:
        """Short identifier used in tool arguments and item refs."""
        return "user" if self.library_type == "user" else self.library_id

    @property
    def prefix(self) -> str:
        segment = "users" if self.library_type == "user" else "groups"
        return f"/{segment}/{self.library_id}"

    def describe(self) -> dict:
        return {
            "library": self.key,
            "name": self.name,
            "type": self.library_type,
        }


class ZoteroClient:
    """A thin layer over the local API, one instance per server process."""

    def __init__(self, config: Settings | None = None) -> None:
        self.settings = config or default_settings
        self._http = httpx.Client(
            base_url=f"{self.settings.api_base}/api",
            timeout=self.settings.request_timeout,
            # Loopback traffic must not be sent through a configured proxy.
            trust_env=False,
            follow_redirects=False,
        )
        self._libraries: list[Library] | None = None
        self._clients: dict[str, Zotero] = {}
        self._local_api_key: str | None = None

    # ------------------------------------------------------------------
    # raw requests

    def get(self, path: str, **params) -> httpx.Response:
        """A GET against the local API, with the common failures explained."""
        try:
            response = self._http.get(path, params=self._clean(params))
        except httpx.ConnectError as exc:
            raise ZoteroUnavailable(ZOTERO_NOT_RUNNING_HELP) from exc
        except httpx.HTTPError as exc:
            raise ZoteroUnavailable(f"Could not reach Zotero: {exc}") from exc

        if response.status_code == 403 and "not enabled" in response.text.lower():
            raise ZoteroUnavailable(LOCAL_API_DISABLED_HELP)
        return response

    def get_json(self, path: str, **params):
        response = self.get(path, **params)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _clean(params: dict) -> dict:
        return {k: v for k, v in params.items() if v is not None}

    # ------------------------------------------------------------------
    # health and discovery

    def check(self) -> dict:
        """Confirm Zotero is reachable and the local API is on."""
        response = self.get("/users/0/collections", limit=1)
        response.raise_for_status()
        return {
            "zotero_version": response.headers.get("X-Zotero-Version", "unknown"),
            "schema_version": response.headers.get("Zotero-Schema-Version", "unknown"),
            "server_id": response.headers.get("Zotero-Server-ID", ""),
        }

    @property
    def libraries(self) -> list[Library]:
        """Every library this Zotero can see, personal first."""
        if self._libraries is None:
            found = [Library("user", "0", "My Library")]
            for group in self.get_json("/users/0/groups", limit=None) or []:
                data = group.get("data", group)
                found.append(
                    Library("group", str(data.get("id", group.get("id"))), data.get("name", "Group"))
                )
            self._libraries = found
        return self._libraries

    def library(self, key: str | None) -> Library:
        """Resolve a library key or name from a tool argument."""
        if key is None or str(key).lower() in USER_ALIASES:
            return self.libraries[0]
        for _ in range(2):
            for library in self.libraries:
                if library.key == str(key) or library.name.lower() == str(key).lower():
                    return library
            # A group joined since the list was read is picked up on a miss.
            self._libraries = None
        known = ", ".join(f"{lib.key} ({lib.name})" for lib in self.libraries)
        raise ValueError(f"Unknown library {key!r}. Available: {known}")

    # ------------------------------------------------------------------
    # pyzotero handles

    def api(self, library: Library) -> Zotero:
        """A pyzotero client bound to one library."""
        if library.key not in self._clients:
            self._clients[library.key] = Zotero(
                library.library_id,
                library.library_type,
                local=True,
                local_api_key=self._local_api_key,
            )
        return self._clients[library.key]

    def authorize_writes(self) -> str:
        """Ask Zotero for a write key, which raises a dialog in the app.

        A key granted without "Always Allow" is single use, so callers must be
        ready to authorise again when a write comes back unauthorised.
        """
        api = Zotero(self.libraries[0].library_id, "user", local=True)
        try:
            result = api.authorize_local(self.settings.app_name)
        except Exception as exc:
            if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
                raise WriteNotPermitted(
                    "Zotero asked for permission to write, and nobody answered in time. "
                    'Look for the dialog in the Zotero window, choose "Always Allow", '
                    "and try again."
                ) from exc
            raise
        self._local_api_key = result["key"]
        # Existing clients were built without a key, so drop them.
        self._clients.clear()
        return self._local_api_key

    def ensure_write_key(self) -> None:
        """Ask for a write key before the first write, rather than after a refusal.

        A retry after a refusal is only safe for a single request. A file
        upload is three, and a retry part way would leave a second, empty
        attachment, so the key is in hand before any of them is sent.
        """
        if self._local_api_key is None:
            self.authorize_writes()

    def require_write_access(self, library: Library) -> None:
        if not self.may_write(library):
            raise WriteNotPermitted(
                f"Changing {library.name} is not allowed. This server may change "
                f"{self.settings.write_scope_description()}. To allow it, add "
                f'"{library.name}" to ZOTERO_WORD_MCP_WRITE_LIBRARIES in the server\'s settings '
                "and restart Claude, or set ZOTERO_WORD_MCP_WRITE_SCOPE to all."
            )

    def may_write(self, library: Library) -> bool:
        return self.settings.may_write_to(library.library_type, library.library_id, library.name)
