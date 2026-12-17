"""The generated field XML must match what Zotero itself writes.

The fixtures were extracted from a manuscript Zotero produced, so they are the
authority here. These tests compare structure rather than bytes: run properties
and revision ids differ between documents and carry no meaning for Zotero.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from lxml import etree

from zotero_word_mcp.word import docx_fields as df

FIXTURES = Path(__file__).parent / "fixtures"
W = df.W


def parse_fixture(name: str) -> list[etree._Element]:
    """Parse a fixture holding a bare sequence of runs.

    A real bibliography field runs across several paragraphs, so the fixture
    starts inside one paragraph and ends inside another. Opening a paragraph
    before it and closing one after balances the tags either way.
    """
    xml = (FIXTURES / name).read_text(encoding="utf-8")
    wrapper = (
        f'<w:body xmlns:w="{df.W_NS}" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml">'
        f"<w:p>{xml}</w:p></w:body>"
    )
    root = etree.fromstring(wrapper.encode("utf-8"))
    return root.findall(f".//{W}r")


def shape(runs: list[etree._Element]) -> list[str]:
    """Reduce runs to the sequence of field parts, ignoring formatting."""
    out = []
    for run in runs:
        for child in run:
            if child.tag == W + "fldChar":
                out.append(child.get(W + "fldCharType"))
            elif child.tag == W + "instrText":
                out.append("instrText")
            elif child.tag == W + "t":
                out.append("text")
    return out


@pytest.fixture(scope="module")
def golden_citation() -> list[etree._Element]:
    return parse_fixture("golden_citation_field.xml")


@pytest.fixture(scope="module")
def golden_bibliography() -> list[etree._Element]:
    return parse_fixture("golden_bibliography_field.xml")


def test_citation_run_sequence_matches_zotero(golden_citation):
    ours = df.citation_field([{"uris": ["http://zotero.org/users/0/items/ABCD1234"]}], "(Smith, 2020)")
    assert shape(ours) == shape(golden_citation)
    assert shape(ours) == ["begin", "instrText", "separate", "text", "end"]


def test_bibliography_run_sequence_matches_zotero(golden_bibliography):
    """Zotero's rendered bibliography holds many text runs; ours holds one.

    Only the field characters around them have to agree, since Zotero rewrites
    everything between separate and end when it refreshes.
    """
    skeleton = [part for part in shape(golden_bibliography) if part != "text"]
    assert skeleton == ["begin", "instrText", "separate", "end"]
    assert [part for part in shape(df.bibliography_field()) if part != "text"] == skeleton


def instr_text(runs: list[etree._Element]) -> str:
    for run in runs:
        for child in run:
            if child.tag == W + "instrText":
                return child.text
    raise AssertionError("no instrText found")


def test_instr_text_keeps_the_leading_space(golden_citation):
    """Zotero matches the literal " ADDIN ZOTERO_", so the space is required."""
    assert instr_text(golden_citation).startswith(" ADDIN ZOTERO_ITEM CSL_CITATION ")
    ours = df.citation_field([{"uris": ["http://zotero.org/users/0/items/K"]}], "x")
    assert instr_text(ours).startswith(" ADDIN ZOTERO_ITEM CSL_CITATION ")
    assert instr_text(ours).endswith(" ")


def test_instr_text_declares_preserved_space(golden_citation):
    xml_space = f"{{{df.XML_NS}}}space"
    for runs in (golden_citation, df.citation_field([{"uris": ["u"]}], "x")):
        for run in runs:
            for child in run:
                if child.tag == W + "instrText":
                    assert child.get(xml_space) == "preserve"


def test_bibliography_code_matches_zotero(golden_bibliography):
    assert instr_text(golden_bibliography) == df.BIBL_FIELD_CODE


def test_citation_json_is_parseable_and_carries_the_uri():
    uri = "http://zotero.org/groups/1234567/items/ABCD2345"
    runs = df.citation_field([{"uris": [uri]}], "(Gibb et al., 2019)")
    payload = instr_text(runs).split("CSL_CITATION ", 1)[1].strip()
    data = json.loads(payload)
    assert data["citationItems"][0]["uris"] == [uri]
    assert data["schema"] == df.CSL_SCHEMA
    assert len(data["citationID"]) == 8


def test_plain_citation_is_omitted():
    """Writing it and having it disagree with the visible text makes Word warn."""
    runs = df.citation_field([{"uris": ["u"]}], "(Smith, 2020)")
    data = json.loads(instr_text(runs).split("CSL_CITATION ", 1)[1].strip())
    assert "plainCitation" not in data["properties"]
    assert "formattedCitation" not in data["properties"]


def test_golden_citation_id_shape():
    """Our ids should look like the ones Zotero generated in the fixture."""
    payload = instr_text(parse_fixture("golden_citation_field.xml"))
    data = json.loads(payload.split("CSL_CITATION ", 1)[1].strip())
    assert re.fullmatch(r"[A-Za-z0-9]{8}", data["citationID"])
    assert re.fullmatch(r"[A-Za-z0-9]{8}", df.random_citation_id())


def test_json_is_compact_like_zoteros(golden_citation):
    """Zotero uses JSON.stringify, which emits no spaces after separators."""
    golden = instr_text(golden_citation)
    assert '", "' not in golden
    ours = instr_text(df.citation_field([{"uris": ["u"], "prefix": "see"}], "x"))
    assert '", "' not in ours


def test_run_properties_are_inherited():
    rpr = etree.fromstring(f'<w:rPr xmlns:w="{df.W_NS}"><w:vertAlign w:val="superscript"/></w:rPr>'.encode())
    runs = df.citation_field([{"uris": ["u"]}], "1,2", rpr=rpr)
    for run in runs:
        assert run.find(W + "rPr") is not None
        assert run.find(f"{W}rPr/{W}vertAlign") is not None


def test_unicode_survives_the_round_trip():
    runs = df.citation_field([{"uris": ["u"], "prefix": "see café — “x” & <y>"}], "x")
    payload = instr_text(runs).split("CSL_CITATION ", 1)[1].strip()
    assert json.loads(payload)["citationItems"][0]["prefix"] == "see café — “x” & <y>"


def test_serialised_runs_escape_xml_specials():
    """lxml owns the escaping; check it actually happens on the way out."""
    runs = df.citation_field([{"uris": ["u"], "prefix": "A & B <t>"}], "x")
    xml = b"".join(etree.tostring(r) for r in runs).decode()
    assert "&amp;" in xml and "&lt;" in xml
    assert "A & B" not in xml


class TestDocumentPreferences:
    def test_matches_the_shape_zotero_wrote(self):
        golden = (FIXTURES / "golden_custom_properties.xml").read_text(encoding="utf-8")
        match = re.search(r'name="ZOTERO_PREF_1"><vt:lpwstr>(.*?)</vt:lpwstr>', golden, re.S)
        assert match, "fixture should carry ZOTERO_PREF_1"
        expected = match.group(1)

        ours = df.DocumentPreferences(style_id="http://www.zotero.org/styles/nature").serialize()

        for fragment in (
            'data-version="3"',
            'id="http://www.zotero.org/styles/nature"',
            'hasBibliography="1"',
            'bibliographyStyleHasBeenSet="1"',
            '<pref name="fieldType" value="Field"/>',
        ):
            assert fragment in ours
            # unescaping the fixture lets us compare like for like
            assert fragment in expected.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')

    def test_single_chunk_when_short_enough(self):
        chunks = df.DocumentPreferences(style_id="http://www.zotero.org/styles/nature").chunks()
        assert [name for name, _ in chunks] == ["ZOTERO_PREF_1"]
        assert len(chunks[0][1]) <= df.MAX_PROPERTY_LENGTH

    def test_splits_at_the_length_limit_without_gaps(self):
        prefs = df.DocumentPreferences(style_id="http://example.org/styles/" + "x" * 300)
        chunks = prefs.chunks()
        assert len(chunks) > 1
        assert [name for name, _ in chunks] == [f"ZOTERO_PREF_{i + 1}" for i in range(len(chunks))]
        assert all(len(value) <= df.MAX_PROPERTY_LENGTH for _, value in chunks)
        assert "".join(value for _, value in chunks) == prefs.serialize()
