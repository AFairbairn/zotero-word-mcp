"""Writing to Zotero: new items, notes, tags and metadata fixes, and the write plumbing.

Writes need a key from ``POST /api/local/authorize``, which raises a
confirmation dialog in Zotero. Unless the person chooses "Always Allow", that
key works once, so an unauthorised response means authorise and retry rather
than fail.
"""

from __future__ import annotations

from typing import Any

from pyzotero.zotero_errors import UserNotAuthorisedError

from .client import Library, ZoteroClient
from .doi import LookupFailed, csl_to_zotero, extract_doi, fetch_csl
from .items import CHILD_TYPES


def _with_write_key(client: ZoteroClient, library: Library, action):
    """Run a write, authorising once and retrying if the key was single use."""
    client.require_write_access(library)
    client.ensure_write_key()
    try:
        return action(client.api(library))
    except Exception as exc:
        if not _looks_unauthorised(exc):
            raise
        client.authorize_writes()
        return action(client.api(library))


def _looks_unauthorised(exc: Exception) -> bool:
    """Whether Zotero refused a write for want of a key, rather than for its content."""
    if isinstance(exc, UserNotAuthorisedError):
        return True
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None) in (401, 403)


def build_item(
    schema: dict[str, Any],
    item_type: str,
    fields: dict[str, str] | None,
    creators: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """A new item from metadata given by hand, checked against Zotero's schema."""
    check_item_type(schema, item_type)
    if not (fields or {}).get("title", "").strip():
        raise ValueError("A new item needs a title.")
    item, _ = apply_metadata_changes({"itemType": item_type}, schema, fields, creators)
    return {k: v for k, v in item.items() if v not in ("", None, [])}


def add_item(
    client: ZoteroClient,
    identifier: str | None = None,
    library: str | None = None,
    collection: str | None = None,
    tags: list[str] | None = None,
    item_type: str | None = None,
    fields: dict[str, str] | None = None,
    creators: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Add an item to Zotero, from a DOI or from metadata given by hand.

    With a DOI, the record comes from doi.org, and any fields or creators
    given replace what it returned. Without one, the item is built from
    item_type, fields and creators. That covers reports, theses, book
    chapters and grey literature that have no DOI.
    """
    doi = extract_doi(identifier) if identifier else None
    if identifier and not doi and not item_type:
        raise LookupFailed(
            f"{identifier!r} does not contain a DOI. To add an item without one, "
            "give item_type, fields (with at least a title) and creators instead."
        )
    if not doi and not item_type:
        raise ValueError("Give a DOI, or an item_type with fields and creators.")
    if doi and item_type:
        raise ValueError(
            "With a DOI the item type comes from the DOI record. Leave item_type out, "
            "and change the type afterwards with zotero_update_item if it is wrong."
        )

    lib = client.library(library)
    client.require_write_access(lib)
    schema = client.get_json("/schema")

    if doi:
        item = csl_to_zotero(fetch_csl(doi), schema)
        if fields or creators is not None:
            item, _ = apply_metadata_changes(item, schema, fields, creators)
    else:
        item = build_item(schema, item_type, fields, creators)

    if tags:
        item["tags"] = [{"tag": t} for t in tags]
    if collection:
        item["collections"] = [collection]

    result = _with_write_key(client, lib, lambda api: api.create_items([item]))

    # A 200 does not mean every object was written, and Zotero applies changes
    # leniently, so the response is checked rather than assumed.
    successful = result.get("successful", {}) if isinstance(result, dict) else {}
    failed = result.get("failed", {}) if isinstance(result, dict) else {}
    if failed:
        reasons = "; ".join(str(v.get("message", v)) for v in failed.values())
        raise RuntimeError(f"Zotero rejected the item: {reasons}")

    created = next(iter(successful.values()), {})
    return {
        "added": True,
        "library": lib.key,
        "key": created.get("key", ""),
        "title": item.get("title", ""),
        "itemType": item.get("itemType", ""),
        "doi": doi or item.get("DOI", ""),
    }


def add_note(client: ZoteroClient, key: str, text: str, library: str | None = None) -> dict[str, Any]:
    """Attach a note to an item. Plain text is wrapped as the HTML Zotero stores."""
    lib = client.library(library)
    client.require_write_access(lib)

    html = text if text.lstrip().startswith("<") else _text_to_html(text)
    note = {"itemType": "note", "note": html, "parentItem": key}

    result = _with_write_key(client, lib, lambda api: api.create_items([note]))
    failed = result.get("failed", {}) if isinstance(result, dict) else {}
    if failed:
        raise RuntimeError(f"Zotero rejected the note: {failed}")
    return {"added": True, "library": lib.key, "parent": key}


def _text_to_html(text: str) -> str:
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    paragraphs = [p.strip() for p in escaped.split("\n\n") if p.strip()]
    return "".join(f"<p>{p.replace(chr(10), '<br/>')}</p>" for p in paragraphs)


def add_tags(client: ZoteroClient, key: str, tags: list[str], library: str | None = None) -> dict[str, Any]:
    """Add tags to an item, keeping the ones it already has."""
    lib = client.library(library)
    client.require_write_access(lib)

    data = client.get_json(f"{lib.prefix}/items/{key}")["data"]
    # Existing tags keep their dicts, so an automatic tag (type 1) stays one.
    current = list(data.get("tags") or [])
    names = {t.get("tag") for t in current}
    current += [{"tag": t} for t in dict.fromkeys(tags) if t not in names]
    data["tags"] = current

    _with_write_key(client, lib, lambda api: api.update_item(data))
    return {"updated": True, "library": lib.key, "key": key, "tags": sorted(t["tag"] for t in current)}


def without_tags(
    current: list[dict[str, Any]], tags: list[str]
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Split an item's tags into those kept, those removed and names it did not have."""
    wanted = set(tags)
    kept = [t for t in current if t.get("tag") not in wanted]
    present = {t.get("tag") for t in current}
    removed = sorted(wanted & present)
    missing = sorted(wanted - present)
    return kept, removed, missing


def remove_tags(
    client: ZoteroClient, key: str, tags: list[str], library: str | None = None
) -> dict[str, Any]:
    """Remove tags from an item. Names must match exactly, including case."""
    if not tags:
        raise ValueError("Name at least one tag to remove.")
    lib = client.library(library)
    client.require_write_access(lib)

    data = client.get_json(f"{lib.prefix}/items/{key}")["data"]
    kept, removed, missing = without_tags(list(data.get("tags") or []), tags)
    result: dict[str, Any] = {"library": lib.key, "key": key, "removed": removed}
    if missing:
        result["not_on_item"] = missing
    if not removed:
        return {"updated": False, **result, "tags": sorted(t["tag"] for t in kept)}

    # The version goes with the update, so Zotero refuses it if the item was
    # edited in the app since it was read.
    _patch(client, lib, key, data["version"], {"tags": kept})
    return {"updated": True, **result, "tags": sorted(t["tag"] for t in kept)}


# Notes, attachments and annotations have their own tools or are made by Zotero,
# and their fields are not bibliographic metadata.
NOT_EDITABLE_TYPES = CHILD_TYPES


def apply_metadata_changes(
    data: dict[str, Any],
    schema: dict[str, Any],
    fields: dict[str, str] | None = None,
    creators: list[dict[str, str]] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Apply field and creator changes to an item's data, checked against the schema.

    Returns the new data and, for each changed field, its old and new value.
    Nothing is changed unless every requested change is valid, so a typo in one
    field name cannot leave the item half edited.
    """
    item_type = data.get("itemType", "")
    if item_type in NOT_EDITABLE_TYPES:
        raise ValueError(f"This is a {item_type}, not a reference; its metadata cannot be edited here.")

    type_schema = next((t for t in schema.get("itemTypes", []) if t.get("itemType") == item_type), None)
    if type_schema is None:
        raise ValueError(f"Zotero's schema has no item type {item_type!r}.")

    valid_fields = {f["field"] for f in type_schema.get("fields", [])}
    # A base field such as publicationTitle is called bookTitle on a book
    # section, and a caller asking for the base name means the mapped one.
    base_to_field = {f["baseField"]: f["field"] for f in type_schema.get("fields", []) if f.get("baseField")}

    new = dict(data)
    changes: dict[str, dict[str, Any]] = {}

    resolved: dict[str, str] = {}
    unknown = []
    for name, value in (fields or {}).items():
        field = name if name in valid_fields else base_to_field.get(name)
        if field is None:
            unknown.append(name)
        else:
            resolved[field] = "" if value is None else str(value)
    if unknown:
        raise ValueError(
            f"A {item_type} has no field {', '.join(sorted(unknown))}. "
            f"Its fields are: {', '.join(sorted(valid_fields))}."
        )

    for field, value in resolved.items():
        old = data.get(field, "")
        if old != value:
            new[field] = value
            changes[field] = {"old": old, "new": value}

    if creators is not None:
        valid_roles = {c["creatorType"] for c in type_schema.get("creatorTypes", [])}
        cleaned = []
        for person in creators:
            role = person.get("creatorType") or "author"
            if role not in valid_roles:
                raise ValueError(
                    f"A {item_type} has no creator role {role!r}. "
                    f"Its roles are: {', '.join(sorted(valid_roles))}."
                )
            if person.get("name"):
                cleaned.append({"creatorType": role, "name": person["name"]})
            elif person.get("lastName"):
                cleaned.append(
                    {
                        "creatorType": role,
                        "firstName": person.get("firstName", ""),
                        "lastName": person["lastName"],
                    }
                )
            else:
                raise ValueError(
                    f"Each creator needs a lastName (with an optional firstName) or a single name: {person}"
                )
        old_creators = data.get("creators") or []
        if cleaned != old_creators:
            new["creators"] = cleaned
            changes["creators"] = {"old": old_creators, "new": cleaned}

    return new, changes


def check_item_type(schema: dict[str, Any], item_type: str) -> None:
    """Refuse a type that does not exist or is not a reference type."""
    known = {t.get("itemType") for t in schema.get("itemTypes", [])} - NOT_EDITABLE_TYPES
    if item_type not in known:
        raise ValueError(
            f"Zotero has no reference type {item_type!r}. Types are: {', '.join(sorted(known))}."
        )


def type_change_body(data: dict[str, Any], schema: dict[str, Any], new_type: str) -> dict[str, Any]:
    """The PATCH body that changes an item's type without losing fields.

    Zotero puts a field the new type lacks into Extra. It does that even for a
    field whose base field the new type has: going from a book section to a
    journal article, bookTitle lands in Extra as "Book Title: ..." instead of
    becoming publicationTitle. Sending the field under its new name in the
    same request avoids that. Fields with no equivalent are left to Zotero.
    """
    types = {t.get("itemType"): t for t in schema.get("itemTypes", [])}
    old_fields = types.get(data.get("itemType"), {}).get("fields", [])
    new_fields = types[new_type].get("fields", [])
    old_base = {f["field"]: f.get("baseField", f["field"]) for f in old_fields}
    new_valid = {f["field"] for f in new_fields}
    new_by_base = {f["baseField"]: f["field"] for f in new_fields if f.get("baseField")}

    body: dict[str, Any] = {"itemType": new_type}
    for field, base in old_base.items():
        value = data.get(field)
        if not value or field in new_valid:
            continue
        target = new_by_base.get(base) or (base if base in new_valid else None)
        if target and not data.get(target):
            body[target] = value
    return body


def _patch(client: ZoteroClient, lib: Library, key: str, version: int, body: dict[str, Any]) -> None:
    """Send only the given properties. Zotero refuses it if the item changed since `version`."""
    _with_write_key(client, lib, lambda api: api.update_item({"key": key, "version": version, **body}))


def _bibliographic(data: dict[str, Any]) -> dict[str, Any]:
    skip = {
        "key",
        "version",
        "itemType",
        "creators",
        "tags",
        "collections",
        "relations",
        "dateAdded",
        "dateModified",
        "parentItem",
        "deleted",
    }
    return {k: v for k, v in data.items() if k not in skip and v not in ("", None, [], {})}


def update_item(
    client: ZoteroClient,
    key: str,
    fields: dict[str, str] | None = None,
    creators: list[dict[str, str]] | None = None,
    library: str | None = None,
    item_type: str | None = None,
) -> dict[str, Any]:
    """Correct an item's metadata: change its type, set or clear fields, or replace its creators."""
    if not fields and creators is None and not item_type:
        raise ValueError("Give an item type, at least one field, or a creators list to change.")

    lib = client.library(library)
    client.require_write_access(lib)
    schema = client.get_json("/schema")

    data = client.get_json(f"{lib.prefix}/items/{key}")["data"]
    old_type = data.get("itemType", "")
    changes: dict[str, Any] = {}

    if item_type and item_type != old_type:
        if old_type in NOT_EDITABLE_TYPES:
            raise ValueError(f"This is a {old_type}, not a reference; its type cannot be changed.")
        check_item_type(schema, item_type)
        # Check the field and creator changes against the new type before
        # writing anything, so a bad field name does not leave the type changed.
        if fields or creators is not None:
            apply_metadata_changes({**data, "itemType": item_type}, schema, fields, creators)

        # Fields with an equivalent in the new type are sent under its name.
        # Zotero puts the rest into Extra, so nothing is lost, and makes an
        # invalid creator role the primary one.
        before = _bibliographic(data)
        _patch(client, lib, key, data["version"], type_change_body(data, schema, item_type))
        data = client.get_json(f"{lib.prefix}/items/{key}")["data"]
        after = _bibliographic(data)
        changes["itemType"] = {
            "old": old_type,
            "new": item_type,
            "fields": {
                f: {"old": before.get(f, ""), "new": after.get(f, "")}
                for f in sorted(set(before) | set(after))
                if before.get(f) != after.get(f)
            },
        }

    if fields or creators is not None:
        data, field_changes = apply_metadata_changes(data, schema, fields, creators)
        if field_changes:
            # The item's version goes with the update, so Zotero refuses it if the item
            # was edited in the app since it was read, instead of overwriting that edit.
            _with_write_key(client, lib, lambda api: api.update_item(data))
            changes.update(field_changes)

    if not changes:
        return {
            "updated": False,
            "library": lib.key,
            "key": key,
            "reason": "The item already has these values.",
        }
    return {"updated": True, "library": lib.key, "key": key, "changes": changes}


def item_uri(item: dict[str, Any]) -> str:
    """The URI Zotero uses for an item in relations."""
    library = item["library"]
    segment = "users" if library["type"] == "user" else "groups"
    return f"http://zotero.org/{segment}/{library['id']}/items/{item['key']}"


def _as_list(value: Any) -> list[str]:
    if not value:
        return []
    return [value] if isinstance(value, str) else list(value)


def _created_key(result: Any, what: str) -> str:
    failed = result.get("failed", {}) if isinstance(result, dict) else {}
    if failed:
        reasons = "; ".join(str(v.get("message", v)) for v in failed.values())
        raise RuntimeError(f"Zotero rejected the {what}: {reasons}")
    return next(iter((result.get("successful") or {}).values()), {}).get("key", "")
