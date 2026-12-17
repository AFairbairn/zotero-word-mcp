"""Metadata edits are checked against Zotero's schema before anything is written."""

from __future__ import annotations

import pytest

from zotero_word_mcp.zotero.write import apply_metadata_changes

SCHEMA = {
    "itemTypes": [
        {
            "itemType": "journalArticle",
            "fields": [
                {"field": "title"},
                {"field": "publicationTitle"},
                {"field": "date"},
                {"field": "pages"},
                {"field": "DOI"},
            ],
            "creatorTypes": [{"creatorType": "author", "primary": True}, {"creatorType": "editor"}],
        },
        {
            "itemType": "bookSection",
            "fields": [{"field": "title"}, {"field": "bookTitle", "baseField": "publicationTitle"}],
            "creatorTypes": [{"creatorType": "author", "primary": True}],
        },
    ]
}

ARTICLE = {
    "key": "ABCD1234",
    "version": 7,
    "itemType": "journalArticle",
    "title": "a paper",
    "date": "2020",
    "pages": "",
    "creators": [{"creatorType": "author", "firstName": "J", "lastName": "Smith"}],
}


def test_changes_only_the_named_fields():
    data, changes = apply_metadata_changes(ARTICLE, SCHEMA, {"title": "A Paper", "pages": "1-9"})
    assert data["title"] == "A Paper"
    assert data["pages"] == "1-9"
    assert data["date"] == "2020"
    assert data["version"] == 7
    assert changes == {"title": {"old": "a paper", "new": "A Paper"}, "pages": {"old": "", "new": "1-9"}}


def test_does_not_modify_the_input():
    apply_metadata_changes(ARTICLE, SCHEMA, {"title": "New"})
    assert ARTICLE["title"] == "a paper"


def test_empty_string_clears_a_field():
    data, changes = apply_metadata_changes(ARTICLE, SCHEMA, {"date": ""})
    assert data["date"] == ""
    assert changes["date"] == {"old": "2020", "new": ""}


def test_unchanged_values_are_not_reported():
    _, changes = apply_metadata_changes(ARTICLE, SCHEMA, {"title": "a paper"})
    assert changes == {}


def test_unknown_field_writes_nothing():
    with pytest.raises(ValueError, match="no field volumee"):
        apply_metadata_changes(ARTICLE, SCHEMA, {"title": "New", "volumee": "3"})


def test_protected_keys_are_not_fields():
    for name in ("key", "version", "itemType", "tags", "collections"):
        with pytest.raises(ValueError):
            apply_metadata_changes(ARTICLE, SCHEMA, {name: "x"})


def test_base_field_name_maps_to_the_type_specific_one():
    section = {"itemType": "bookSection", "title": "Ch", "bookTitle": ""}
    data, changes = apply_metadata_changes(section, SCHEMA, {"publicationTitle": "The Book"})
    assert data["bookTitle"] == "The Book"
    assert "publicationTitle" not in data
    assert list(changes) == ["bookTitle"]


def test_creators_replace_the_list():
    people = [
        {"lastName": "Smith", "firstName": "Jane"},
        {"name": "WHO", "creatorType": "editor"},
    ]
    data, changes = apply_metadata_changes(ARTICLE, SCHEMA, creators=people)
    assert data["creators"] == [
        {"creatorType": "author", "firstName": "Jane", "lastName": "Smith"},
        {"creatorType": "editor", "name": "WHO"},
    ]
    assert "creators" in changes


def test_invalid_creator_role_is_rejected():
    with pytest.raises(ValueError, match="no creator role"):
        apply_metadata_changes(ARTICLE, SCHEMA, creators=[{"lastName": "X", "creatorType": "director"}])


def test_creator_without_a_name_is_rejected():
    with pytest.raises(ValueError, match="lastName"):
        apply_metadata_changes(ARTICLE, SCHEMA, creators=[{"firstName": "Jane"}])


def test_notes_are_not_edited_here():
    with pytest.raises(ValueError, match="note"):
        apply_metadata_changes({"itemType": "note", "note": "x"}, SCHEMA, {"note": "y"})


def test_type_change_moves_base_fields_both_ways():
    from zotero_word_mcp.zotero.write import type_change_body

    to_section = type_change_body(
        {"itemType": "journalArticle", "publicationTitle": "J", "title": "T"}, SCHEMA, "bookSection"
    )
    assert to_section == {"itemType": "bookSection", "bookTitle": "J"}
    to_article = type_change_body(
        {"itemType": "bookSection", "bookTitle": "B", "title": "T"}, SCHEMA, "journalArticle"
    )
    assert to_article == {"itemType": "journalArticle", "publicationTitle": "B"}


def test_type_change_leaves_unmapped_fields_to_zotero():
    from zotero_word_mcp.zotero.write import type_change_body

    body = type_change_body(
        {"itemType": "journalArticle", "pages": "1-9", "DOI": "10.1/x"}, SCHEMA, "bookSection"
    )
    assert body == {"itemType": "bookSection"}


def test_new_item_from_metadata():
    from zotero_word_mcp.zotero.write import build_item

    item = build_item(
        SCHEMA,
        "bookSection",
        {"title": "Ch 1", "publicationTitle": "The Book"},
        [{"lastName": "Smith", "firstName": "J"}],
    )
    assert item == {
        "itemType": "bookSection",
        "title": "Ch 1",
        "bookTitle": "The Book",
        "creators": [{"creatorType": "author", "firstName": "J", "lastName": "Smith"}],
    }


def test_new_item_needs_a_title_and_valid_fields():
    from zotero_word_mcp.zotero.write import build_item

    with pytest.raises(ValueError, match="title"):
        build_item(SCHEMA, "journalArticle", {"date": "2004"}, None)
    with pytest.raises(ValueError, match="no field institution"):
        build_item(SCHEMA, "journalArticle", {"title": "T", "institution": "X"}, None)
    with pytest.raises(ValueError, match="no reference type"):
        build_item(SCHEMA, "pamphlet", {"title": "T"}, None)
