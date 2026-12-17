"""Merging follows Zotero's own Merge Items, and refuses what Zotero would refuse."""

from __future__ import annotations

import pytest

from zotero_word_mcp.zotero.merge import plan_merge
from zotero_word_mcp.zotero.write import check_item_type, item_uri

LIB = {"type": "user", "id": 42}


def item(key, item_type="journalArticle", **data):
    return {"key": key, "library": LIB, "data": {"key": key, "itemType": item_type, **data}}


def uri(key):
    return f"http://zotero.org/users/42/items/{key}"


def test_group_uri():
    assert (
        item_uri({"key": "K", "library": {"type": "group", "id": 7}}) == "http://zotero.org/groups/7/items/K"
    )


def test_tags_and_collections_are_combined():
    plan = plan_merge(
        item("M", tags=[{"tag": "a"}], collections=["C1"]),
        [item("D", tags=[{"tag": "b"}, {"tag": "auto", "type": 1}], collections=["C2", "C1"])],
    )
    assert plan["tags"] == [{"tag": "a"}, {"tag": "auto", "type": 1}, {"tag": "b"}]
    assert plan["collections"] == ["C1", "C2"]


def test_master_records_what_it_replaces():
    plan = plan_merge(item("M"), [item("D1"), item("D2")])
    assert plan["relations"]["dc:replaces"] == [uri("D1"), uri("D2")]


def test_earlier_merges_carry_over():
    plan = plan_merge(item("M"), [item("D", relations={"dc:replaces": uri("OLD")})])
    assert plan["relations"]["dc:replaces"] == [uri("OLD"), uri("D")]


def test_related_items_carry_over_without_self_links():
    plan = plan_merge(
        item("M", relations={"dc:relation": [uri("D")]}),
        [item("D", relations={"dc:relation": [uri("M"), uri("X")]})],
    )
    assert plan["relations"]["dc:relation"] == [uri("X")]


def test_different_types_are_refused():
    with pytest.raises(ValueError, match="one type"):
        plan_merge(item("M"), [item("D", "book")])


def test_master_cannot_be_in_others():
    with pytest.raises(ValueError, match="also in the list"):
        plan_merge(item("M"), [item("M")])


def test_trashed_master_is_refused():
    with pytest.raises(ValueError, match="trash"):
        plan_merge(item("M", deleted=True), [item("D")])


def test_notes_cannot_be_merged():
    with pytest.raises(ValueError, match="only references"):
        plan_merge(item("M", "note"), [item("D", "note")])


SCHEMA = {"itemTypes": [{"itemType": "book"}, {"itemType": "report"}, {"itemType": "note"}]}


def test_item_type_must_exist():
    check_item_type(SCHEMA, "report")
    with pytest.raises(ValueError, match="no reference type"):
        check_item_type(SCHEMA, "Report")
    with pytest.raises(ValueError, match="no reference type"):
        check_item_type(SCHEMA, "note")
