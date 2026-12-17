"""The checks that keep a mistake from reaching the library or the document."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from zotero_word_mcp.config import Settings
from zotero_word_mcp.word import applescript, inword
from zotero_word_mcp.zotero import attach
from zotero_word_mcp.zotero.search import _within_years
from zotero_word_mcp.zotero.write import _looks_unauthorised


class TestWriteScope:
    def test_personal_library_only_by_default(self):
        s = Settings()
        assert s.may_write_to("user", "0")
        assert not s.may_write_to("group", "123")

    def test_named_groups_are_allowed(self):
        s = Settings(write_libraries=("123",))
        assert s.may_write_to("group", "123")
        assert not s.may_write_to("group", "456")

    def test_groups_can_be_named(self):
        s = Settings(write_libraries=("Lab Papers",))
        assert s.may_write_to("group", "123", "lab papers")
        assert not s.may_write_to("group", "456", "Other Group")

    def test_none_blocks_everything(self):
        assert not Settings(write_scope="none").may_write_to("user", "0")

    def test_all_allows_groups(self):
        assert Settings(write_scope="all").may_write_to("group", "456")


class TestLocalFiles:
    def test_pdf_is_allowed(self, tmp_path):
        f = tmp_path / "paper.pdf"
        f.write_bytes(b"%PDF-1.7")
        assert attach.check_local_file(str(f)) == f.resolve()

    def test_hidden_folder_is_refused(self, tmp_path):
        d = tmp_path / ".ssh"
        d.mkdir()
        f = d / "notes.txt"
        f.write_text("x")
        with pytest.raises(PermissionError, match="hidden"):
            attach.check_local_file(str(f))

    def test_key_file_is_refused(self, tmp_path):
        f = tmp_path / "id_ed25519"
        f.write_text("secret")
        with pytest.raises(PermissionError, match="not a document"):
            attach.check_local_file(str(f))


def test_download_over_the_cap_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(attach, "MAX_DOWNLOAD_BYTES", 10)
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"%PDF-" + b"x" * 100))
    with httpx.Client(transport=transport) as http, pytest.raises(attach.DownloadFailed, match="larger than"):
        attach.download("https://example.org/a.pdf", tmp_path, http)


@pytest.mark.parametrize("date", ["2020", "15 March 2020", "March 15, 2020", "2020-03-15", "03/2020"])
def test_year_filter_reads_common_date_forms(date):
    assert _within_years({"date": date}, 2019, 2021)


def test_year_filter_drops_undated_items():
    assert not _within_years({"date": ""}, 2019, None)


class TestUnauthorised:
    def test_status_401(self):
        response = httpx.Response(401, request=httpx.Request("POST", "http://x"))
        assert _looks_unauthorised(httpx.HTTPStatusError("no", request=response.request, response=response))

    def test_a_message_mentioning_401_is_not_enough(self):
        assert not _looks_unauthorised(ValueError("title has 401 characters"))


class TestDocuments:
    @pytest.fixture
    def documents(self, monkeypatch):
        docs = [
            applescript.WordDocument("Draft.docx", "/a/Draft.docx", True),
            applescript.WordDocument("Draft 2.docx", "/b/Draft 2.docx", True),
        ]
        monkeypatch.setattr(applescript, "list_documents", lambda: docs)
        return docs

    def test_exact_name_wins(self, documents):
        assert applescript.find_document("Draft.docx") is documents[0]

    def test_ambiguous_partial_name_is_refused(self, documents):
        with pytest.raises(applescript.WordError, match="more than one"):
            applescript.find_document("draft")


def test_references_heading_must_be_the_whole_line():
    text = "Contents\nReferences\t12\nIntro\nReferences to earlier work\nReferences\nEnd"
    assert inword._references_heading(text) == "References"


@pytest.mark.parametrize(
    "profiles",
    [
        "Library/Application Support/Zotero/Profiles",
        "AppData/Roaming/Zotero/Zotero/Profiles",
        ".zotero/zotero",
    ],
)
def test_data_dir_is_read_from_the_profile_on_each_system(tmp_path, monkeypatch, profiles):
    from zotero_word_mcp.config import find_data_dir

    prefs = tmp_path / profiles / "abc.default" / "prefs.js"
    prefs.parent.mkdir(parents=True)
    prefs.write_text('user_pref("extensions.zotero.dataDir", "/data/zotero");\n')
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("APPDATA", raising=False)
    assert find_data_dir() == "/data/zotero"


def test_windows_data_dir_backslashes_are_unescaped(tmp_path, monkeypatch):
    from zotero_word_mcp.config import find_data_dir

    prefs = tmp_path / "AppData/Roaming/Zotero/Zotero/Profiles/abc.default/prefs.js"
    prefs.parent.mkdir(parents=True)
    prefs.write_text('user_pref("extensions.zotero.dataDir", "C:\\\\Users\\\\me\\\\Zotero");\n')
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("APPDATA", raising=False)
    assert find_data_dir() == "C:\\Users\\me\\Zotero"


class TestOpenInWord:
    def test_lock_file_means_open(self, tmp_path):
        doc = tmp_path / "Manuscript.docx"
        doc.write_bytes(b"")
        (tmp_path / "~$nuscript.docx").write_bytes(b"")
        assert applescript.is_open_in_word(str(doc))

    def test_short_name_lock_file(self, tmp_path):
        doc = tmp_path / "a.docx"
        doc.write_bytes(b"")
        (tmp_path / "~$a.docx").write_bytes(b"")
        assert applescript.is_open_in_word(str(doc))

    def test_no_lock_file_and_not_listed_means_closed(self, tmp_path, monkeypatch):
        doc = tmp_path / "Manuscript.docx"
        doc.write_bytes(b"")
        monkeypatch.setattr(applescript, "is_running", lambda: False)
        assert not applescript.is_open_in_word(str(doc))
