"""Turning a DOI into a Zotero item.

Neither the local API nor `pyzotero` can turn an identifier into an item, so
the metadata is fetched from the DOI registry and mapped into Zotero's item
format. The mapping is not invented here: Zotero publishes it at ``/api/schema``
under the ``csl`` key, covering 32 item types, the text and date fields, and 24
creator roles. It is read from the running Zotero so it always matches the
database being written to, which matters because the schema version served by
the website lags the one in the app.

Zotero's connector has an ``/connector/import`` endpoint that would skip the
mapping entirely, but it saves into whatever library and collection happens to
be selected in the Zotero window. That cannot honour a configured write scope,
so it is not used.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>]+)", re.I)

# Crossref answers content negotiation with its own type vocabulary rather than
# CSL's, and Zotero rejects the result until the type is corrected.
CROSSREF_TYPE_ALIASES = {
    "journal-article": "article-journal",
    "book-chapter": "chapter",
    "proceedings-article": "paper-conference",
    "posted-content": "article",
    "journal-issue": "article-journal",
    "report-component": "report",
    "peer-review": "review",
}

CSL_ACCEPT = "application/vnd.citationstyles.csl+json"


class LookupFailed(RuntimeError):
    """The identifier could not be resolved to any metadata."""


def extract_doi(text: str) -> str | None:
    """Pull a DOI out of a bare identifier, a URL, or a sentence."""
    cleaned = text.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    match = DOI_RE.search(cleaned)
    return match.group(1).rstrip(".,;)") if match else None


def fetch_csl(doi: str, timeout: float = 20.0) -> dict[str, Any]:
    """Fetch CSL JSON for a DOI from whichever agency registered it."""
    try:
        response = httpx.get(
            f"https://doi.org/{doi}",
            headers={"Accept": CSL_ACCEPT},
            follow_redirects=True,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise LookupFailed(f"Could not reach doi.org: {exc}") from exc

    if response.status_code == 404:
        raise LookupFailed(f"No record found for DOI {doi}.")
    # A DOI that does not resolve comes back as an HTML error page, not JSON.
    if "json" not in response.headers.get("content-type", ""):
        raise LookupFailed(f"DOI {doi} did not return metadata.")
    response.raise_for_status()
    return response.json()


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _target_field(mapped: Any) -> str:
    """Zotero's schema gives some field mappings as a list and some as a string."""
    if isinstance(mapped, list):
        return mapped[0]
    return str(mapped)


def _date_parts_to_string(value: Any) -> str:
    """CSL dates arrive as nested lists of numbers."""
    if isinstance(value, dict):
        parts = value.get("date-parts") or []
        if parts and isinstance(parts[0], list):
            return "-".join(str(p) for p in parts[0])
        if value.get("literal"):
            return str(value["literal"])
        if value.get("raw"):
            return str(value["raw"])
    return str(value) if value else ""


def csl_to_zotero(csl: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Map a CSL record onto a Zotero item using Zotero's published mapping."""
    mapping = schema.get("csl", {})
    type_map: dict[str, list[str]] = mapping.get("types", {})
    field_map: dict[str, Any] = mapping.get("fields", {})
    name_map: dict[str, str] = mapping.get("names", {})

    csl_type = csl.get("type", "")
    csl_type = CROSSREF_TYPE_ALIASES.get(csl_type, csl_type)
    item_type = (type_map.get(csl_type) or ["document"])[0]

    item: dict[str, Any] = {"itemType": item_type}

    # The schema gives text fields as lists of candidate Zotero fields but date
    # fields as plain strings, so both shapes have to be accepted.
    for csl_field, zotero_field in field_map.get("text", {}).items():
        if csl_field in csl and csl[csl_field] not in (None, ""):
            item[_target_field(zotero_field)] = str(_first(csl[csl_field]))

    for csl_field, zotero_field in field_map.get("date", {}).items():
        if csl_field in csl:
            rendered = _date_parts_to_string(csl[csl_field])
            if rendered:
                item[_target_field(zotero_field)] = rendered

    # The creator mapping is published as Zotero role to CSL role, and several
    # Zotero roles share one CSL role. Inverting it naively lets "creator" win
    # over "author", so an exact name match is preferred.
    reverse_names: dict[str, str] = {}
    for zotero_role, csl_role in name_map.items():
        if csl_role not in reverse_names or zotero_role == csl_role:
            reverse_names[csl_role] = zotero_role
    creators = []
    for csl_role, zotero_role in reverse_names.items():
        for person in csl.get(csl_role) or []:
            if not isinstance(person, dict):
                continue
            if person.get("literal"):
                creators.append({"creatorType": zotero_role, "name": person["literal"]})
            else:
                creators.append(
                    {
                        "creatorType": zotero_role,
                        "firstName": person.get("given", ""),
                        "lastName": person.get("family", ""),
                    }
                )
    if creators:
        item["creators"] = creators

    if csl.get("DOI") and "DOI" not in item:
        item["DOI"] = csl["DOI"]

    return {k: v for k, v in item.items() if v not in (None, "", [])}
