"""Downloads are checked before they become attachments."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from zotero_word_mcp.zotero.attach import (
    DownloadFailed,
    attachment_payload,
    check_download,
    download,
    download_filename,
)

PDF = b"%PDF-1.7\n%fake\n"


def test_pdf_passes():
    check_download("https://x/a.pdf", "application/octet-stream", PDF)


def test_landing_page_is_refused():
    with pytest.raises(DownloadFailed, match="web page"):
        check_download("https://x/a.pdf", "text/html; charset=utf-8", b"<!DOCTYPE html><html>")


def test_html_without_content_type_is_refused():
    with pytest.raises(DownloadFailed, match="web page"):
        check_download("https://x/a", "", b"  <html><body>Sign in</body></html>")


def test_empty_is_refused():
    with pytest.raises(DownloadFailed, match="empty"):
        check_download("https://x/a.pdf", "application/pdf", b"")


def test_filename_from_content_disposition():
    name = download_filename("https://x/download?id=3", 'attachment; filename="Smith 2020.pdf"', PDF)
    assert name == "Smith 2020.pdf"


def test_filename_from_url_gets_pdf_extension():
    assert download_filename("https://x/content/pdf/10.1038", None, PDF) == "10.1038.pdf"


def test_filename_strips_path_characters():
    name = download_filename("https://x/a", 'attachment; filename="../../etc/passwd"', b"data")
    assert "/" not in name and not name.startswith(".")


def test_download_follows_redirect_and_saves(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/doi":
            return httpx.Response(302, headers={"location": "https://pub.example/paper.pdf"})
        return httpx.Response(200, content=PDF, headers={"content-type": "application/pdf"})

    http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    path = download("https://pub.example/doi", tmp_path, http)
    assert path.name == "paper.pdf"
    assert path.read_bytes() == PDF


def test_download_http_error(tmp_path: Path):
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(DownloadFailed, match="403"):
        download("https://pub.example/paper.pdf", tmp_path, http)


def test_payload_for_pdf(tmp_path: Path):
    f = tmp_path / "paper"
    f.write_bytes(PDF)
    payload = attachment_payload(f, None)
    assert payload["linkMode"] == "imported_file"
    assert payload["contentType"] == "application/pdf"
    assert payload["title"] == "Full Text PDF"
    assert payload["filename"] == str(f)
