"""Copies between libraries follow Zotero's drag and drop, and are not made twice."""

from __future__ import annotations

from zotero_claude.zotero.client import Library
from zotero_claude.zotero.filing import LINKED, copy_body, linked_copy

GROUP = Library("group", "77", "Lab")
USER = Library("user", "0", "My Library")


def source(relations=None):
    return {
        "key": "SRC1",
        "library": {"type": "user", "id": 42},
        "data": {
            "key": "SRC1",
            "version": 9,
            "itemType": "journalArticle",
            "title": "A paper",
            "tags": [{"tag": "soundscape"}],
            "collections": ["MINE1"],
            "relations": relations or {},
            "dateAdded": "2024-01-01T00:00:00Z",
            "dateModified": "2024-01-02T00:00:00Z",
        },
    }


def test_copy_keeps_metadata_and_tags():
    body = copy_body(source()["data"], "http://zotero.org/users/42/items/SRC1", "GRP1")
    assert body["title"] == "A paper"
    assert body["tags"] == [{"tag": "soundscape"}]
    assert body["itemType"] == "journalArticle"


def test_copy_drops_what_belongs_to_the_original_library():
    body = copy_body(source()["data"], "u", None)
    for field in ("key", "version", "dateAdded", "dateModified"):
        assert field not in body
    assert body["collections"] == []


def test_copy_is_filed_and_linked():
    body = copy_body(source()["data"], "http://zotero.org/users/42/items/SRC1", "GRP1")
    assert body["collections"] == ["GRP1"]
    assert body["relations"] == {LINKED: ["http://zotero.org/users/42/items/SRC1"]}


def test_existing_copy_in_group_is_found():
    s = source({LINKED: ["http://zotero.org/groups/77/items/COPY1"]})
    assert linked_copy(s, GROUP) == "COPY1"


def test_copy_in_another_group_does_not_count():
    s = source({LINKED: "http://zotero.org/groups/99/items/COPY1"})
    assert linked_copy(s, GROUP) is None


def test_copy_back_into_personal_library_is_found():
    s = source({LINKED: ["http://zotero.org/users/42/items/ORIG"]})
    assert linked_copy(s, USER) == "ORIG"


def test_no_links_means_no_copy():
    assert linked_copy(source(), GROUP) is None
