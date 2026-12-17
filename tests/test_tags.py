"""Removing tags leaves the others, and their type, untouched."""

from zotero_word_mcp.zotero.write import without_tags

TAGS = [{"tag": "include"}, {"tag": "to_check"}, {"tag": "Parrots", "type": 1}, {"tag": "excluded"}]


def test_removes_only_named_tags_and_keeps_types():
    kept, removed, missing = without_tags(TAGS, ["to_check", "excluded"])
    assert kept == [{"tag": "include"}, {"tag": "Parrots", "type": 1}]
    assert removed == ["excluded", "to_check"]
    assert missing == []


def test_names_are_exact():
    kept, removed, missing = without_tags(TAGS, ["parrots", "excl_E6"])
    assert kept == TAGS
    assert removed == []
    assert missing == ["excl_E6", "parrots"]
