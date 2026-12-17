"""Mapping the web address Word reports for OneDrive files to the file on disk."""

from zotero_word_mcp.word.applescript import local_path


def test_onedrive_address_maps_to_the_synced_file(tmp_path):
    synced = tmp_path / "OneDrive-Personal" / "Manuscripts" / "My paper"
    synced.mkdir(parents=True)
    (synced / "draft v3.docx").write_bytes(b"x")
    address = "https://d.docs.live.net/0123456789abcdef/Manuscripts/My%20paper/draft%20v3.docx"
    assert local_path(address, cloud_storage=tmp_path) == str(synced / "draft v3.docx")


def test_unencoded_spaces_also_map(tmp_path):
    synced = tmp_path / "OneDrive-Personal" / "Manuscripts" / "My paper"
    synced.mkdir(parents=True)
    (synced / "draft v3.docx").write_bytes(b"x")
    address = "https://d.docs.live.net/0123456789abcdef/Manuscripts/My paper/draft v3.docx"
    assert local_path(address, cloud_storage=tmp_path) == str(synced / "draft v3.docx")


def test_local_paths_are_left_alone(tmp_path):
    assert local_path("/Users/me/paper.docx", cloud_storage=tmp_path) == "/Users/me/paper.docx"


def test_address_without_a_synced_copy_is_left_alone(tmp_path):
    (tmp_path / "OneDrive-Personal").mkdir()
    address = "https://d.docs.live.net/abc/Elsewhere/paper.docx"
    assert local_path(address, cloud_storage=tmp_path) == address
