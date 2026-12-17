"""The citation field builder, source parsing, and placing citations in Word text."""

from __future__ import annotations

import json
import zipfile

import httpx
import pytest
from lxml import etree

from zotero_word_mcp.word import inword, verify
from zotero_word_mcp.word.citation import ItemInfo, ItemNotFound, build_citation, source, zotero_lookup
from zotero_word_mcp.word.docx_fields import W_NS, W
from zotero_word_mcp.word.refs import ItemRef, RefError, parse_uri


def field_json(citation) -> dict:
    code = citation.code
    assert code.startswith(" ADDIN ZOTERO_ITEM CSL_CITATION ")
    return json.loads(code[len(" ADDIN ZOTERO_ITEM CSL_CITATION ") :])


def fake_lookup(ref: ItemRef) -> ItemInfo:
    return ItemInfo(
        uri=f"http://zotero.org/users/7654321/items/{ref.item_key}",
        label=f"{ref.item_key.title()} et al., 2022",
        year="2022",
        item_data={"id": "x", "type": "article-journal", "title": ref.item_key},
    )


class TestSource:
    def test_search_ref_in_a_group(self):
        assert source("1234567/ABCD2345").ref == ItemRef("group", "1234567", "ABCD2345")

    def test_search_ref_in_the_personal_library(self):
        assert source("user/ABCD1234").ref == ItemRef("user", "0", "ABCD1234")

    def test_short_uri(self):
        assert source("zg:1234567:ABCD2345").ref == ItemRef("group", "1234567", "ABCD2345")

    def test_bare_key_takes_the_library(self):
        assert source("KEY", library="1234567").ref == ItemRef("group", "1234567", "KEY")
        assert source("KEY").ref == ItemRef("user", "0", "KEY")

    def test_full_uri(self):
        assert parse_uri("http://zotero.org/groups/1234567/items/ABCD2345") == ItemRef(
            "group", "1234567", "ABCD2345"
        )

    def test_uri_of_a_library_that_never_synced(self):
        assert parse_uri("http://zotero.org/users/local/abcXYZ/items/KEY") == ItemRef("user", "0", "KEY")

    def test_unknown_library_name_is_refused(self):
        with pytest.raises(RefError):
            source("Some Group/KEY")


class FakeClient:
    def __init__(self, status):
        self.status = status

    def get_json(self, path, **params):
        request = httpx.Request("GET", "http://127.0.0.1" + path)
        response = httpx.Response(self.status, request=request)
        response.raise_for_status()
        return {"data": {}, "csljson": None}


class TestLookup:
    def test_item_zotero_does_not_have_is_an_error(self):
        lookup = zotero_lookup(FakeClient(404))
        with pytest.raises(ItemNotFound, match="KEY"):
            build_citation([source("user/KEY")], lookup)

    def test_zotero_failing_falls_back_to_the_uri(self):
        lookup = zotero_lookup(FakeClient(500))
        assert lookup(ItemRef("user", "0", "KEY")).uri == "http://zotero.org/users/0/items/KEY"


class TestBuildCitation:
    def test_offline_field_carries_the_uri(self):
        data = field_json(build_citation([source("1234567/ABCD2345")]))
        assert data["citationItems"] == [{"uris": ["http://zotero.org/groups/1234567/items/ABCD2345"]}]

    def test_plain_citation_matches_the_visible_text(self):
        citation = build_citation([source("user/SMITH"), source("user/JONES")], fake_lookup)
        props = field_json(citation)["properties"]
        assert citation.display_text == "(Smith et al., 2022; Jones et al., 2022)"
        assert props["plainCitation"] == citation.display_text
        assert props["formattedCitation"] == citation.display_text

    def test_lookup_supplies_uri_and_item_data(self):
        item = field_json(build_citation([source("user/SMITH")], fake_lookup))["citationItems"][0]
        assert item["uris"] == ["http://zotero.org/users/7654321/items/SMITH"]
        assert item["itemData"]["title"] == "SMITH"

    def test_options_reach_the_field_and_the_placeholder(self):
        citation = build_citation(
            [source("user/SMITH", prefix="see", locator="p. 4", suppress_author=True)],
            fake_lookup,
        )
        item = field_json(citation)["citationItems"][0]
        assert item["prefix"] == "see"
        assert (item["locator"], item["label"]) == ("4", "page")
        assert item["suppress-author"] is True
        assert citation.display_text == "(see 2022, p. 4)"

    def test_code_is_stable(self):
        citation = build_citation([source("user/A")])
        assert citation.code == citation.code

    def test_ooxml_is_a_complete_field(self):
        ooxml = build_citation([source("user/A")]).ooxml()
        p = etree.fromstring(f'<w:p xmlns:w="{W_NS}">{ooxml}</w:p>')
        kinds = [c.get(W + "fldCharType") for c in p.iter(W + "fldChar")]
        assert kinds == ["begin", "separate", "end"]

    def test_no_items_is_an_error(self):
        with pytest.raises(ValueError):
            build_citation([])


def state(main: str, footnotes: str = "") -> inword.DocumentState:
    return inword.DocumentState(
        texts={"main": main, "footnotes": footnotes, "endnotes": ""},
        field_codes=[],
        property_names=[],
    )


class TestPlacement:
    def test_unique_anchor(self):
        p = inword.anchor_placement(state("Birds sing. Bats do not."), "Birds sing", [])
        assert (p.story, p.occurrence, p.mode) == ("main", 1, "after")

    def test_anchor_in_a_footnote(self):
        p = inword.anchor_placement(state("Body.", "A note here."), "note here", [])
        assert p.story == "footnotes"

    def test_ambiguous_anchor_is_refused(self):
        with pytest.raises(inword.InWordError, match="2 times"):
            inword.anchor_placement(state("birds and birds"), "birds", [])

    def test_occurrence_picks_one(self):
        p = inword.anchor_placement(state("birds and birds"), "birds", [], occurrence=2)
        assert p.occurrence == 2

    def test_missing_anchor_is_refused(self):
        with pytest.raises(inword.InWordError, match="not in the document"):
            inword.anchor_placement(state("Birds sing."), "Bats", [])

    def test_no_space_mode(self):
        p = inword.anchor_placement(state("Birds sing."), "Birds sing", [], space=False)
        assert p.mode == "attach"

    def test_long_anchor_counts_occurrences_of_its_find_prefix(self):
        head = "x" * inword.FIND_PREFIX
        text = f"{head} first. {head} second."
        p = inword.anchor_placement(state(text), f"{head} second", [])
        assert p.occurrence == 2

    def test_references_heading_found_in_osascript_output(self):
        assert inword._references_heading("Intro\nBody\nReferences\nEnd") == "References"


def write_docx(path, body_xml: str) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{W_NS}"><w:body><w:p>{body_xml}</w:p></w:body></w:document>',
        )


class TestVerify:
    def test_inspect_counts_citations(self, tmp_path):
        path = tmp_path / "a.docx"
        write_docx(path, "<w:r><w:t>Claim.</w:t></w:r>")
        before = verify.inspect(path)
        assert (before.citations, before.has_bibliography) == (0, False)

        write_docx(path, build_citation([source("user/AB")]).ooxml())
        after = verify.inspect(path)
        assert after.citations == 1
        assert after.sha256 != before.sha256
        assert after.is_linked(1)

    def test_wait_gives_up_on_a_file_without_the_citations(self, tmp_path):
        path = tmp_path / "a.docx"
        write_docx(path, "<w:r><w:t>Claim.</w:t></w:r>")
        state, linked = verify.wait_until_linked(path, 1, timeout=0)
        assert not linked
        assert state is not None and state.citations == 0
