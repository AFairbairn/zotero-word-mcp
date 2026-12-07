"""Filing items into collections, and copying items between libraries."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

from .attach import attachment_payload
from .client import Library, ZoteroClient
from .pdf import attachment_path
from .write import NOT_EDITABLE_TYPES, _as_list, _created_key, _patch, _with_write_key, item_uri

# ----------------------------------------------------------------------
# collections
#
# A collection key belongs to one library, and an item can only be filed into
# a collection of its own library. Zotero accepts an unknown key and reports
# the item as written, so the key is checked first, and a key from another
# library is named as such, with the tool that copies an item across.


def collection_library(client: ZoteroClient, collection: str) -> Library | None:
    """The library that holds a collection key, or None."""
    for lib in client.libraries:
        if client.get(f"{lib.prefix}/collections/{collection}").status_code == 200:
            return lib
    return None


def _check_collection(client: ZoteroClient, lib: Library, collection: str) -> dict[str, Any]:
    response = client.get(f"{lib.prefix}/collections/{collection}")
    if response.status_code == 200:
        return response.json()["data"]
    owner = collection_library(client, collection)
    if owner is None:
        raise ValueError(
            f"No collection {collection!r} in any library. List them with zotero_list_collections."
        )
    raise ValueError(
        f"Collection {collection} is in {owner.name} (library {owner.key}), and the item is in "
        f"{lib.name}. An item can only be filed in a collection of its own library. "
        "Use zotero_copy_to_library to copy it into that library's collection."
    )


def _set_collections(
    client: ZoteroClient, lib: Library, key: str, change
) -> tuple[dict[str, Any], list[str]]:
    item = client.get_json(f"{lib.prefix}/items/{key}")
    data = item["data"]
    if data.get("parentItem"):
        raise ValueError(
            f"{key} is a {data.get('itemType')} under {data['parentItem']}. "
            "Only top-level items go in collections; file the parent instead."
        )
    collections = sorted(change(set(data.get("collections") or [])))
    _patch(client, lib, key, data["version"], {"collections": collections})
    return data, collections


def add_to_collection(
    client: ZoteroClient, key: str, collection: str, library: str | None = None
) -> dict[str, Any]:
    """File an item into a collection, leaving any others it is in."""
    lib = client.library(library)
    client.require_write_access(lib)
    _check_collection(client, lib, collection)
    _, collections = _set_collections(client, lib, key, lambda c: c | {collection})
    return {"updated": True, "library": lib.key, "key": key, "collections": collections}


def remove_from_collection(
    client: ZoteroClient, key: str, collection: str, library: str | None = None
) -> dict[str, Any]:
    """Take an item out of one collection. The item stays in the library."""
    lib = client.library(library)
    client.require_write_access(lib)
    current = client.get_json(f"{lib.prefix}/items/{key}")["data"].get("collections") or []
    if collection not in current:
        return {
            "updated": False,
            "library": lib.key,
            "key": key,
            "collections": sorted(current),
            "note": f"{key} was not in collection {collection}.",
        }
    _, collections = _set_collections(client, lib, key, lambda c: c - {collection})
    return {"updated": True, "library": lib.key, "key": key, "collections": collections}


def move_to_collection(
    client: ZoteroClient,
    key: str,
    from_collection: str,
    to_collection: str,
    library: str | None = None,
) -> dict[str, Any]:
    """Move an item from one collection to another in the same library, in one write."""
    lib = client.library(library)
    client.require_write_access(lib)
    _check_collection(client, lib, to_collection)
    _, collections = _set_collections(client, lib, key, lambda c: (c - {from_collection}) | {to_collection})
    return {"updated": True, "library": lib.key, "key": key, "collections": collections}


def create_collection(
    client: ZoteroClient, name: str, parent: str | None = None, library: str | None = None
) -> dict[str, Any]:
    """Create a collection, at the top level or inside another."""
    name = name.strip()
    if not name:
        raise ValueError("A collection needs a name.")
    lib = client.library(library)
    client.require_write_access(lib)
    if parent:
        _check_collection(client, lib, parent)

    existing = client.get_json(f"{lib.prefix}/collections", limit=None) or []
    for c in existing:
        d = c["data"]
        if d["name"].casefold() == name.casefold() and (d.get("parentCollection") or None) == (
            parent or None
        ):
            return {
                "created": False,
                "library": lib.key,
                "key": d["key"],
                "name": d["name"],
                "note": "A collection with this name is already there, so it was reused.",
            }

    body = {"name": name, "parentCollection": parent or False}
    result = _with_write_key(client, lib, lambda api: api.create_collections([body]))
    failed = result.get("failed", {}) if isinstance(result, dict) else {}
    if failed:
        raise RuntimeError(f"Zotero rejected the collection: {failed}")
    created = next(iter((result.get("successful") or {}).values()), {})
    return {
        "created": True,
        "library": lib.key,
        "key": created.get("key", ""),
        "name": name,
        "parent": parent,
    }


# ----------------------------------------------------------------------
# copying between libraries
#
# Zotero cannot move an item from one library to another. Dragging an item
# into a group library copies it, with its notes and stored files, and links
# the two copies with an owl:sameAs relation. The link is how Zotero knows not
# to copy the same item twice, and it is followed here for the same reason.
# Linked files are not copied, because a group library cannot hold them.
# Annotations stay with the original; the local API cannot create them.

LINKED = "owl:sameAs"
COPY_SKIP = {
    "key",
    "version",
    "collections",
    "relations",
    "dateAdded",
    "dateModified",
    "parentItem",
    "deleted",
}


def copy_body(data: dict[str, Any], source_uri: str, collection: str | None) -> dict[str, Any]:
    """The new item for a copy in another library."""
    body = {k: v for k, v in data.items() if k not in COPY_SKIP}
    body["relations"] = {LINKED: [source_uri]}
    body["collections"] = [collection] if collection else []
    return body


def linked_copy(source: dict[str, Any], target: Library) -> str | None:
    """The key of an existing copy of `source` in `target`, from its owl:sameAs links."""
    segment = "users" if target.library_type == "user" else "groups"
    for uri in _as_list((source["data"].get("relations") or {}).get(LINKED)):
        match = re.match(rf"http://zotero\.org/{segment}/(\w+)/items/(\w+)$", uri)
        if match and (target.library_type == "user" or match.group(1) == target.library_id):
            return match.group(2)
    return None


def _copy_linking_back(client: ZoteroClient, target: Library, title: str, source_uri: str) -> str | None:
    """An item in `target` linked to `source_uri`, outside the trash.

    The original records its copy only when this server may write to the
    original's library. Otherwise the link is on the copy alone, so copies
    are looked for by title and checked for the link.
    """
    if not title:
        return None
    found = client.get_json(f"{target.prefix}/items/top", q=title, qmode="titleCreatorYear", limit=25) or []
    for item in found:
        d = item["data"]
        if not d.get("deleted") and source_uri in _as_list((d.get("relations") or {}).get(LINKED)):
            return d["key"]
    return None


def copy_to_library(
    client: ZoteroClient,
    key: str,
    to_library: str,
    collection: str | None = None,
    library: str | None = None,
) -> dict[str, Any]:
    """Copy an item, its notes and stored files into another library."""

    src = client.library(library)
    dst = client.library(to_library)
    if src.key == dst.key:
        raise ValueError("The item is already in that library. Use zotero_add_to_collection.")
    client.require_write_access(dst)
    if collection:
        _check_collection(client, dst, collection)

    source = client.get_json(f"{src.prefix}/items/{key}")
    data = source["data"]
    if data.get("itemType") in NOT_EDITABLE_TYPES:
        raise ValueError(f"{key} is a {data['itemType']}. Copy the item it belongs to.")

    existing = linked_copy(source, dst)
    if not (existing and client.get(f"{dst.prefix}/items/{existing}").status_code == 200):
        existing = _copy_linking_back(client, dst, data.get("title", ""), item_uri(source))
    if existing:
        result = {
            "copied": False,
            "library": dst.key,
            "key": existing,
            "note": f"{dst.name} already has a copy of this item, so nothing was copied.",
        }
        if collection:
            result["collections"] = add_to_collection(client, existing, collection, dst.key)["collections"]
        return result

    new_key = _created_key(
        _with_write_key(
            client, dst, lambda api: api.create_items([copy_body(data, item_uri(source), collection)])
        ),
        "item",
    )

    children = client.get_json(f"{src.prefix}/items/{key}/children", limit=None) or []
    copied, skipped = [], []
    for child in children:
        cd = child["data"]
        kind = cd.get("itemType")
        label = cd.get("title") or kind
        try:
            if kind == "note":
                note = {
                    "itemType": "note",
                    "note": cd.get("note", ""),
                    "parentItem": new_key,
                    "tags": cd.get("tags") or [],
                }
                _created_key(
                    _with_write_key(client, dst, lambda api, note=note: api.create_items([note])), "note"
                )
                copied.append({"type": "note"})
            elif kind == "attachment" and cd.get("linkMode") == "linked_url":
                att = {k: v for k, v in cd.items() if k not in COPY_SKIP}
                att["parentItem"] = new_key
                _created_key(
                    _with_write_key(client, dst, lambda api, att=att: api.create_items([att])), "link"
                )
                copied.append({"type": "link", "title": label})
            elif kind == "attachment" and cd.get("linkMode") in {"imported_file", "imported_url"}:
                path = attachment_path(client, src, cd["key"])
                if path is None or not path.is_file():
                    skipped.append({"title": label, "reason": "the file is not on this computer"})
                    continue
                with tempfile.TemporaryDirectory(prefix="zotero-claude-") as tmp:
                    # The uploader names the stored file after the path it is given.
                    staged = Path(tmp) / (cd.get("filename") or path.name)
                    staged.write_bytes(path.read_bytes())
                    payload = attachment_payload(staged, cd.get("title"))
                    if cd.get("contentType"):
                        payload["contentType"] = cd["contentType"]
                    up = _with_write_key(
                        client,
                        dst,
                        lambda api, payload=payload: api.upload_attachments(
                            [dict(payload)], parentid=new_key
                        ),
                    )
                if not (up.get("success") or up.get("unchanged")):
                    skipped.append(
                        {"title": label, "reason": f"Zotero did not store it: {up.get('failure')}"}
                    )
                    continue
                copied.append({"type": "file", "title": label})
            elif kind == "attachment":
                skipped.append(
                    {
                        "title": label,
                        "reason": "a linked file, which points to a path on one computer and is not copied",
                    }
                )
        except Exception as exc:  # one bad child should not lose the rest
            skipped.append({"title": label, "reason": str(exc)})

    # Zotero links both copies. The original is only changed where writes are allowed.
    linked_back = False
    if client.settings.may_write_to(src.library_type, src.library_id):
        relations = {k: _as_list(v) for k, v in (data.get("relations") or {}).items()}
        new_uri = item_uri(
            {"key": new_key, "library": {"type": dst.library_type, "id": _library_id(client, dst)}}
        )
        relations.setdefault(LINKED, [])
        if new_uri not in relations[LINKED]:
            relations[LINKED].append(new_uri)
        try:
            latest = client.get_json(f"{src.prefix}/items/{key}")["data"]["version"]
            _patch(client, src, key, latest, {"relations": relations})
            linked_back = True
        except Exception:
            linked_back = False

    result: dict[str, Any] = {
        "copied": True,
        "library": dst.key,
        "key": new_key,
        "title": data.get("title", ""),
        "collection": collection,
        "children_copied": copied,
        "original": {"library": src.key, "key": key, "linked": linked_back},
    }
    if skipped:
        result["children_skipped"] = skipped
    return result


def _library_id(client: ZoteroClient, lib: Library) -> str:
    """The real id Zotero uses in URIs. The local API calls the personal library 0."""
    if lib.library_type == "group":
        return lib.library_id
    items = client.get_json(f"{lib.prefix}/items", limit=1) or []
    return str(items[0]["library"]["id"]) if items else "0"
