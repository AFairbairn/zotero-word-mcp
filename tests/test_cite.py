"""Citation rendering.

Zotero owns citation formatting. These tests cover the small amount of parsing
this package does around it: recognising a numbered style so it can be
explained, and reading library-qualified item references.
"""

from __future__ import annotations

from zotero_word_mcp.zotero.cite import is_numbered, split_ref


class TestSplitRef:
    def test_qualified_ref(self):
        assert split_ref("1234567/ABCD2345", None) == ("1234567", "ABCD2345")

    def test_bare_key_uses_the_default(self):
        assert split_ref("ABCD2345", "user") == ("user", "ABCD2345")

    def test_bare_key_without_a_default(self):
        assert split_ref("ABCD2345", None) == ("", "ABCD2345")

    def test_user_library_ref(self):
        assert split_ref("user/ABCD1234", None) == ("user", "ABCD1234")


class TestIsNumbered:
    def test_recognises_numbered_styles(self):
        assert is_numbered("1. Smith, J. A paper.")
        assert is_numbered("[1] Smith, J.")
        assert is_numbered("(1) Smith, J.")

    def test_author_date_is_not_numbered(self):
        assert not is_numbered("Smith, J. (2020). A paper.")
        assert not is_numbered("")

    def test_a_title_starting_with_a_year_is_not_a_number(self):
        assert not is_numbered("2020s housing policy, a review.")


class TestDoiNormalisation:
    """Zotero stores whatever a source gave it, so the same DOI takes many forms."""

    def test_forms_of_the_same_doi_match(self):
        from zotero_word_mcp.zotero.search import normalise_doi

        bare = "10.1000/j.example.2021.100123"
        for form in (
            bare,
            f"https://doi.org/{bare}",
            f"http://dx.doi.org/{bare}",
            f"doi:{bare}",
            f"  {bare.upper()}  ",
        ):
            assert normalise_doi(form) == bare

    def test_empty_stays_empty(self):
        from zotero_word_mcp.zotero.search import normalise_doi

        assert normalise_doi("") == ""
        assert normalise_doi(None) == ""

    def test_different_dois_stay_different(self):
        from zotero_word_mcp.zotero.search import normalise_doi

        # A preprint and its published version are separate works.
        assert normalise_doi("10.1000/preprint.123/v1") != normalise_doi("10.1000/journal.2024.456")
