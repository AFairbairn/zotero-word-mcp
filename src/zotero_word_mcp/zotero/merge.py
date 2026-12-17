"""Merging duplicate items, as Zotero's Merge Items does."""

from __future__ import annotations

from typing import Any

from .client import ZoteroClient
from .write import NOT_EDITABLE_TYPES, _as_list, _patch, item_uri

#
# This does what Zotero's Merge Items does. The master keeps its own fields.
# It gains the others' tags, collections and related items, and their notes and
# attachments move under it, with annotations following their attachment. The
# master records each merged item in a dc:replaces relation, which is how
# Zotero sends citations of a merged item in Word documents to the master on
# the next refresh. The others go to the trash, not deleted, so a wrong merge
# can be undone from the trash.

REPLACES = "dc:replaces"
RELATED = "dc:relation"


def plan_merge(master: dict[str, Any], others: list[dict[str, Any]]) -> dict[str, Any]:
    """Work out the master's new tags, collections and relations.

    Takes full items as the API returns them and returns the properties to
    write to the master. Raises if the items cannot be merged.
    """
    m = master["data"]
    if m.get("itemType") in NOT_EDITABLE_TYPES:
        raise ValueError(f"{m['key']} is a {m['itemType']}; only references can be merged.")
    if m.get("deleted"):
        raise ValueError(f"{m['key']} is in the trash. Restore it in Zotero, or pick another master.")
    for other in others:
        o = other["data"]
        if o["key"] == m["key"]:
            raise ValueError("The master is also in the list of items to merge into it.")
        if o.get("itemType") != m.get("itemType"):
            raise ValueError(
                f"{o['key']} is a {o.get('itemType')} and the master is a {m.get('itemType')}. "
                "Zotero only merges items of one type. Change the type with zotero_update_item first."
            )

    tags = {(t["tag"], t.get("type", 0)) for t in m.get("tags") or []}
    collections = set(m.get("collections") or [])
    relations = {k: _as_list(v) for k, v in (m.get("relations") or {}).items()}
    master_uri = item_uri(master)
    merged_uris = {item_uri(o) for o in others}

    for other in others:
        o = other["data"]
        tags |= {(t["tag"], t.get("type", 0)) for t in o.get("tags") or []}
        collections |= set(o.get("collections") or [])
        for predicate, values in (o.get("relations") or {}).items():
            relations.setdefault(predicate, [])
            relations[predicate] += _as_list(values)
        relations.setdefault(REPLACES, []).append(item_uri(other))

    # A relation from one merged item to another, or to the master, would end
    # up pointing at the master itself.
    cleaned = {}
    for predicate, values in relations.items():
        keep = []
        for uri in values:
            if uri == master_uri or (predicate != REPLACES and uri in merged_uris) or uri in keep:
                continue
            keep.append(uri)
        if keep:
            cleaned[predicate] = keep

    return {
        "tags": [{"tag": t, "type": ty} if ty else {"tag": t} for t, ty in sorted(tags)],
        "collections": sorted(collections),
        "relations": cleaned,
    }


def merge_items(
    client: ZoteroClient, master: str, others: list[str], library: str | None = None
) -> dict[str, Any]:
    """Merge duplicate items into one master, as Zotero's Merge Items does."""
    others = list(dict.fromkeys(k for k in others if k))
    if not others:
        raise ValueError("Name at least one item to merge into the master.")

    lib = client.library(library)
    client.require_write_access(lib)

    master_item = client.get_json(f"{lib.prefix}/items/{master}")
    other_items = [client.get_json(f"{lib.prefix}/items/{k}") for k in others]
    for other in other_items:
        if other["data"].get("deleted"):
            raise ValueError(f"{other['data']['key']} is already in the trash. Restore it in Zotero first.")
    update = plan_merge(master_item, other_items)

    # Zotero has no transaction across requests, so a failure part way is
    # reported with what was already done, for the person to finish or undo.
    done: list[str] = []
    moved: list[dict[str, Any]] = []
    trashed: list[str] = []
    try:
        _patch(client, lib, master, master_item["data"]["version"], update)
        done.append(f"gave {master} the others' tags, collections and relations")
        for other in others:
            for child in client.get_json(f"{lib.prefix}/items/{other}/children", limit=None) or []:
                cd = child["data"]
                _patch(client, lib, cd["key"], cd["version"], {"parentItem": master})
                moved.append({"key": cd["key"], "type": cd.get("itemType"), "title": cd.get("title", "")})
        for other in others:
            version = client.get_json(f"{lib.prefix}/items/{other}")["data"]["version"]
            _patch(client, lib, other, version, {"deleted": 1})
            trashed.append(other)
    except Exception as exc:
        if moved:
            done.append("moved " + ", ".join(m["key"] for m in moved) + f" under {master}")
        if trashed:
            done.append("moved " + ", ".join(trashed) + " to the trash")
        so_far = "; ".join(done) or "nothing was changed"
        raise RuntimeError(f"The merge stopped part way ({exc}). Done so far: {so_far}.") from exc

    # Zotero's merge dialog offers to drop a second copy of the same PDF. That
    # is left to the person, but identical files are pointed out.
    attachments: dict[str, list[str]] = {}
    for child in client.get_json(f"{lib.prefix}/items/{master}/children", limit=None) or []:
        md5 = child["data"].get("md5")
        if md5:
            attachments.setdefault(md5, []).append(child["data"]["key"])
    identical = [keys for keys in attachments.values() if len(keys) > 1]

    result: dict[str, Any] = {
        "merged": True,
        "library": lib.key,
        "master": master,
        "trashed": others,
        "children_moved": moved,
        "tags": [t["tag"] for t in update["tags"]],
        "collections": update["collections"],
    }
    if identical:
        result["identical_attachments"] = identical
    return result
