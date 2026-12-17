"""The MCP server: Zotero and Word, exposed to Claude as tools.

Runs over stdio by default, which is how a local client such as Claude Desktop
or Claude Code starts it. The same tools are served over HTTP with
``--transport http`` for a client that cannot start a local process.
"""

from __future__ import annotations

import argparse
import logging

from .app import mcp
from .tools import edit, library, word  # noqa: F401  (importing registers the tools)


def main() -> None:
    parser = argparse.ArgumentParser(description="Zotero tools for Claude.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="stdio for a local client such as Claude Desktop; http to serve over a port.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8321)
    args = parser.parse_args()

    # Logs go to stderr, which the client keeps apart from the protocol.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    if args.transport == "http":
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        # The banner goes to stderr and so does not corrupt the protocol, but a
        # client that surfaces stderr shows it as noise on every start.
        mcp.run(show_banner=False)


if __name__ == "__main__":
    main()
