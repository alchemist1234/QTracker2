"""Tests for GitHub release checking, asset selection and download verification."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import threading
import urllib.error

import pytest

from qtracker.core.errors import OperationCancelled, UpdateError
from qtracker.core.update import (
    DEFAULT_CACHE_TTL_SECONDS,
    GITHUB_ATOM_FEED,
    GITHUB_LATEST_API,
    ReleaseAsset,
    UpdateInfo,
    check_for_update,
    download_update,
    is_newer_version,
    load_update_cache,
    parse_atom_feed,
    parse_latest_release,
    parse_sha256sums,
    parse_version,
    select_asset,
    sha256_file,
)


class FakeResponse:
    def __init__(self, data: bytes, headers: dict | None = None):
        self._stream = io.BytesIO(data)
        self.headers = headers or {}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, responses: dict[str, bytes | Exception]):
        self.responses = responses
        self.requests = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.requests.append((url, dict(request.header_items()), timeout))
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, tuple):
            data, headers = result
            return FakeResponse(data, headers)
        return FakeResponse(result)


def _release_payload(version: str = "v3.6.0") -> dict:
    return {
        "tag_name": version,
        "name": f"QTracker {version.lstrip('v')}",
        "body": "## Changes\n\n- New update dialog",
        "html_url": f"https://github.com/alchemist1234/QTracker2/releases/tag/{version}",
        "published_at": "2026-12-23T00:00:00Z",
        "assets": [
            {
                "name": f"QTracker-Setup-{version.lstrip('v')}.exe",
                "browser_download_url": f"https://example.test/QTracker-Setup-{version.lstrip('v')}.exe",
                "size": 12345,
                "digest": "",
            },
            {
                "name": f"QTracker-{version.lstrip('v')}-arm64.dmg",
                "browser_download_url": f"https://example.test/QTracker-{version.lstrip('v')}-arm64.dmg",
                "size": 23456,
                "digest": "",
            },
            {
                "name": f"QTracker-{version.lstrip('v')}-x86_64.dmg",
                "browser_download_url": f"https://example.test/QTracker-{version.lstrip('v')}-x86_64.dmg",
                "size": 34567,
                "digest": "",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://example.test/SHA256SUMS.txt",
                "size": 100,
                "digest": "",
            },
        ],
    }


def test_version_parsing_and_comparison():
    assert parse_version("v3.6.0") == (3, 6, 0)
    assert parse_version("3.10.1-beta") == (3, 10, 1)
    assert parse_version("3") == (3, 0, 0)
    assert is_newer_version("v3.6.0", "3.5.0") is True
    assert is_newer_version("3.5.0", "3.5.0") is False
    assert is_newer_version("3.4.9", "3.5.0") is False
    assert is_newer_version("3.10.0", "3.9.9") is True
    with pytest.raises(UpdateError) as excinfo:
        parse_version("not-a-version")
    assert excinfo.value.code == "update_bad_version"


def test_parse_release_and_asset_selection():
    info = parse_latest_release(_release_payload("v3.6.0"), "3.5.0")
    assert info.has_update is True
    assert info.latest_version == "3.6.0"
    assert info.release_name == "QTracker 3.6.0"
    assert info.notes.startswith("## Changes")
    assert info.html_url.endswith("/tag/v3.6.0")
    assert len(info.assets) == 4
    assert info.checksum_asset().name == "SHA256SUMS.txt"

    win_asset = select_asset(info.assets, system="win32", machine="AMD64")
    assert win_asset.name == "QTracker-Setup-3.6.0.exe"
    arm = select_asset(info.assets, system="darwin", machine="arm64")
    assert arm.name == "QTracker-3.6.0-arm64.dmg"
    intel = select_asset(info.assets, system="darwin", machine="x86_64")
    assert intel.name == "QTracker-3.6.0-x86_64.dmg"
    assert select_asset(info.assets, system="linux", machine="x86_64") is None
    assert info.asset_for(system="win32", machine="x64") is win_asset

    current = parse_latest_release(_release_payload("v3.5.0"), "3.5.0")
    assert current.has_update is False


def test_parse_release_invalid_payload():
    with pytest.raises(UpdateError) as excinfo:
        parse_latest_release([], "3.5.0")
    assert excinfo.value.code == "update_invalid_response"
    with pytest.raises(UpdateError) as excinfo:
        parse_latest_release({"assets": []}, "3.5.0")
    assert excinfo.value.code == "update_invalid_response"
    with pytest.raises(UpdateError) as excinfo:
        parse_latest_release({"tag_name": "v-not-valid"}, "3.5.0")
    assert excinfo.value.code == "update_bad_version"


def test_check_for_update_uses_github_api_and_handles_errors():
    payload = json.dumps(_release_payload("v3.6.0")).encode("utf-8")
    opener = FakeOpener({GITHUB_LATEST_API: payload})
    info = check_for_update("3.5.0", opener=opener, timeout=3.0)
    assert info.latest_version == "3.6.0" and info.has_update is True
    url, headers, timeout = opener.requests[0]
    assert url == GITHUB_LATEST_API
    assert timeout == 3.0
    assert headers.get("Accept") == "application/vnd.github+json"
    assert headers.get("User-agent", "").startswith("QTracker/")

    http_403 = urllib.error.HTTPError(GITHUB_LATEST_API, 403, "rate", {}, None)
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=FakeOpener({GITHUB_LATEST_API: http_403}), fallback=False)
    assert excinfo.value.code == "update_rate_limited"

    http_404 = urllib.error.HTTPError(GITHUB_LATEST_API, 404, "missing", {}, None)
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=FakeOpener({GITHUB_LATEST_API: http_404}))
    assert excinfo.value.code == "update_no_release"

    network_error = urllib.error.URLError("offline")
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=FakeOpener({GITHUB_LATEST_API: network_error}), fallback=False)
    assert excinfo.value.code == "update_network_error"

    bad_json = FakeOpener({GITHUB_LATEST_API: b"{not json"})
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=bad_json, fallback=False)
    assert excinfo.value.code == "update_invalid_response"


def test_parse_sha256sums_and_sha256_file(tmp_path):
    data = b"hello update"
    digest = hashlib.sha256(data).hexdigest()
    text = f"{digest}  QTracker-Setup-3.6.0.exe\n{'0' * 64} *dist/other.dmg\n# comment\nbad line\n"
    checksums = parse_sha256sums(text)
    assert checksums["QTracker-Setup-3.6.0.exe"] == digest
    assert checksums["other.dmg"] == "0" * 64
    assert len(checksums) == 2
    path = tmp_path / "blob.bin"
    path.write_bytes(data)
    assert sha256_file(path) == digest


def test_download_update_verifies_checksum_and_progress(tmp_path):
    info = parse_latest_release(_release_payload("v3.6.0"), "3.5.0")
    asset = info.asset_for(system="win32", machine="AMD64")
    data = b"installer bytes" * 1000
    digest = hashlib.sha256(data).hexdigest()
    checksum_text = f"{digest}  {asset.name}\n".encode("utf-8")
    opener = FakeOpener(
        {
            asset.url: (data, {"Content-Length": str(len(data))}),
            "https://example.test/SHA256SUMS.txt": checksum_text,
        }
    )
    progress = []
    result = download_update(
        info,
        tmp_path,
        system="win32",
        machine="AMD64",
        opener=opener,
        progress=lambda done, total: progress.append((done, total)),
    )
    assert result.path == tmp_path / asset.name
    assert result.path.read_bytes() == data
    assert result.verified is True
    assert progress[0][0] == 0 and progress[-1] == (len(data), len(data))
    assert not (tmp_path / (asset.name + ".part")).exists()

    # Checksum mismatch must fail and remove the downloaded installer.
    bad_opener = FakeOpener(
        {
            asset.url: (data, {"Content-Length": str(len(data))}),
            "https://example.test/SHA256SUMS.txt": f"{'f' * 64}  {asset.name}\n".encode("utf-8"),
        }
    )
    with pytest.raises(UpdateError) as excinfo:
        download_update(info, tmp_path, system="win32", machine="AMD64", opener=bad_opener)
    assert excinfo.value.code == "update_checksum_mismatch"
    assert not (tmp_path / asset.name).exists()


def test_download_update_uses_asset_digest_and_handles_missing_asset(tmp_path):
    payload = _release_payload("v3.6.0")
    data = b"digest verified"
    payload["assets"][0]["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
    info = parse_latest_release(payload, "3.5.0")
    opener = FakeOpener({info.assets[0].url: data})
    result = download_update(info, tmp_path, system="win32", machine="AMD64", opener=opener)
    assert result.verified is True
    assert result.path.read_bytes() == data
    # Only the asset URL is requested; SHA256SUMS.txt is not needed.
    assert [url for url, _headers, _timeout in opener.requests] == [info.assets[0].url]

    no_asset = parse_latest_release({**_release_payload("v3.6.0"), "assets": []}, "3.5.0")
    with pytest.raises(UpdateError) as excinfo:
        download_update(no_asset, tmp_path, system="win32", machine="AMD64", opener=opener)
    assert excinfo.value.code == "update_no_asset"


def test_download_update_cancellation_and_http_error(tmp_path):
    info = parse_latest_release(_release_payload("v3.6.0"), "3.5.0")
    asset = info.asset_for(system="win32", machine="AMD64")
    cancel = threading.Event()
    cancel.set()
    opener = FakeOpener({asset.url: b"data"})
    with pytest.raises(OperationCancelled):
        download_update(
            info,
            tmp_path,
            system="win32",
            machine="AMD64",
            opener=opener,
            cancel=cancel,
        )
    assert not list(tmp_path.iterdir())

    http_error = urllib.error.HTTPError(asset.url, 500, "boom", {}, None)
    with pytest.raises(UpdateError) as excinfo:
        download_update(
            info,
            tmp_path,
            system="win32",
            machine="AMD64",
            opener=FakeOpener({asset.url: http_error}),
        )
    assert excinfo.value.code == "update_download_error"
    assert not list(tmp_path.iterdir())


def test_download_update_cleans_part_on_incomplete_read_and_unexpected_error(tmp_path):
    info = parse_latest_release(_release_payload("v3.6.0"), "3.5.0")
    asset = info.asset_for(system="win32", machine="AMD64")

    class FailingResponse(FakeResponse):
        def __init__(self, exc: BaseException):
            super().__init__(b"")
            self._exc = exc

        def read(self, size: int = -1) -> bytes:
            raise self._exc

    for exc in (http.client.IncompleteRead(b"partial"), RuntimeError("unexpected")):
        def opener(request, timeout=None, _exc=exc):
            return FailingResponse(_exc)

        with pytest.raises(UpdateError if isinstance(exc, http.client.HTTPException) else RuntimeError) as excinfo:
            download_update(
                info,
                tmp_path,
                system="win32",
                machine="AMD64",
                opener=opener,
            )
        if isinstance(exc, http.client.HTTPException):
            assert excinfo.value.code == "update_download_error"
            assert "连接中断" in str(excinfo.value)
        assert not list(tmp_path.iterdir())


def _atom_feed(version: str = "v3.6.0", title: str = "QTracker 3.6.0") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
  <title>Release notes from QTracker2</title>
  <entry>
    <id>tag:github.com,2008:Repository/123/{version}</id>
    <updated>2026-12-23T00:00:00Z</updated>
    <link rel="alternate" type="text/html" href="https://github.com/alchemist1234/QTracker2/releases/tag/{version}"/>
    <title>{title}</title>
    <content type="html">&lt;h2&gt;Changes&lt;/h2&gt;&lt;p&gt;Details for {version}&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Added Atom fallback&lt;/li&gt;&lt;li&gt;Cached updates&lt;/li&gt;&lt;/ul&gt;</content>
  </entry>
</feed>
""".encode("utf-8")


def test_parse_atom_feed_and_assets():
    info = parse_atom_feed(_atom_feed(), "3.5.0")
    assert info.latest_version == "3.6.0"
    assert info.tag_name == "v3.6.0"
    assert info.release_name == "QTracker 3.6.0"
    assert "Added Atom fallback" in info.notes
    assert "- Added Atom fallback" in info.notes
    assert info.html_url.endswith("/releases/tag/v3.6.0")
    assert info.published_at == "2026-12-23T00:00:00Z"
    win = info.asset_for(system="win32", machine="AMD64")
    assert win.name == "QTracker-Setup-3.6.0.exe"
    assert win.url == "https://github.com/alchemist1234/QTracker2/releases/download/v3.6.0/QTracker-Setup-3.6.0.exe"
    arm = info.asset_for(system="darwin", machine="arm64")
    assert arm.name == "QTracker-3.6.0-arm64.dmg"
    assert info.checksum_asset().url.endswith("/v3.6.0/SHA256SUMS.txt")

    with pytest.raises(UpdateError) as excinfo:
        parse_atom_feed("<feed></feed>", "3.5.0")
    assert excinfo.value.code == "update_no_release"
    with pytest.raises(UpdateError) as excinfo:
        parse_atom_feed("<not-xml", "3.5.0")
    assert excinfo.value.code == "update_invalid_response"


def test_check_for_update_falls_back_to_atom_on_api_failure():
    http_403 = urllib.error.HTTPError(GITHUB_LATEST_API, 403, "rate", {}, None)
    opener = FakeOpener(
        {
            GITHUB_LATEST_API: http_403,
            GITHUB_ATOM_FEED: _atom_feed(),
        }
    )
    info = check_for_update("3.5.0", opener=opener)
    assert info.latest_version == "3.6.0" and info.has_update is True
    assert "Added Atom fallback" in info.notes
    assert [url for url, _headers, _timeout in opener.requests] == [GITHUB_LATEST_API, GITHUB_ATOM_FEED]
    atom_headers = opener.requests[1][1]
    assert "atom+xml" in atom_headers.get("Accept", "")

    network_opener = FakeOpener(
        {
            GITHUB_LATEST_API: urllib.error.URLError("offline"),
            GITHUB_ATOM_FEED: _atom_feed("v3.7.0", "QTracker 3.7.0"),
        }
    )
    network_info = check_for_update("3.5.0", opener=network_opener)
    assert network_info.latest_version == "3.7.0"

    bad_json_opener = FakeOpener(
        {
            GITHUB_LATEST_API: b"{not json",
            GITHUB_ATOM_FEED: _atom_feed(),
        }
    )
    assert check_for_update("3.5.0", opener=bad_json_opener).latest_version == "3.6.0"

    # 404 means no release exists yet; no Atom request should be needed.
    not_found_opener = FakeOpener({GITHUB_LATEST_API: urllib.error.HTTPError(GITHUB_LATEST_API, 404, "missing", {}, None)})
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=not_found_opener)
    assert excinfo.value.code == "update_no_release"
    assert len(not_found_opener.requests) == 1


def test_check_for_update_atom_fallback_failure_and_disabled():
    opener = FakeOpener(
        {
            GITHUB_LATEST_API: urllib.error.HTTPError(GITHUB_LATEST_API, 403, "rate", {}, None),
            GITHUB_ATOM_FEED: urllib.error.HTTPError(GITHUB_ATOM_FEED, 500, "boom", {}, None),
        }
    )
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=opener)
    assert excinfo.value.code == "update_rate_limited"
    assert "Atom 回退失败" in str(excinfo.value)
    assert [url for url, _headers, _timeout in opener.requests] == [GITHUB_LATEST_API, GITHUB_ATOM_FEED]

    disabled_opener = FakeOpener({GITHUB_LATEST_API: urllib.error.HTTPError(GITHUB_LATEST_API, 403, "rate", {}, None)})
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=disabled_opener, fallback=False)
    assert excinfo.value.code == "update_rate_limited"
    assert len(disabled_opener.requests) == 1

    # If the Atom fallback shows no published releases, treat it as "no new version".
    empty_feed_opener = FakeOpener(
        {
            GITHUB_LATEST_API: urllib.error.HTTPError(GITHUB_LATEST_API, 403, "rate", {}, None),
            GITHUB_ATOM_FEED: b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>",
        }
    )
    with pytest.raises(UpdateError) as excinfo:
        check_for_update("3.5.0", opener=empty_feed_opener)
    assert excinfo.value.code == "update_no_release"


def test_check_for_update_cache_ttl_force_and_version_recompute(tmp_path):
    cache_path = tmp_path / "cache" / "update_cache.json"
    payload = json.dumps(_release_payload("v3.6.0")).encode("utf-8")
    first_opener = FakeOpener({GITHUB_LATEST_API: payload})
    info = check_for_update("3.5.0", opener=first_opener, cache_path=cache_path, now=1000.0)
    assert info.latest_version == "3.6.0"
    assert cache_path.is_file()
    assert len(first_opener.requests) == 1
    cached = load_update_cache(cache_path, current_version="3.5.0")
    assert cached is not None
    cached_info, checked_at, source = cached
    assert cached_info.latest_version == "3.6.0"
    assert checked_at == 1000.0
    assert source == "api"
    assert cached_info.assets[0].name == info.assets[0].name

    # Within the TTL, no network request is made.
    second_opener = FakeOpener({GITHUB_LATEST_API: b"unexpected"})
    cached_again = check_for_update(
        "3.5.0",
        opener=second_opener,
        cache_path=cache_path,
        now=1000.0 + 60,
    )
    assert cached_again.latest_version == "3.6.0"
    assert len(second_opener.requests) == 0

    # Cached metadata follows the running version even after the app updates.
    newer_running = check_for_update(
        "3.6.0",
        opener=second_opener,
        cache_path=cache_path,
        now=1000.0 + 60,
    )
    assert newer_running.current_version == "3.6.0"
    assert newer_running.has_update is False

    # Expired cache triggers a fresh request and updates the cache.
    newer_payload = json.dumps(_release_payload("v3.7.0")).encode("utf-8")
    refreshed_opener = FakeOpener({GITHUB_LATEST_API: newer_payload})
    refreshed = check_for_update(
        "3.5.0",
        opener=refreshed_opener,
        cache_path=cache_path,
        now=1000.0 + DEFAULT_CACHE_TTL_SECONDS + 1,
    )
    assert refreshed.latest_version == "3.7.0"
    assert len(refreshed_opener.requests) == 1

    # force bypasses a fresh cache (explicit "check again" action).
    force_opener = FakeOpener({GITHUB_LATEST_API: payload})
    forced = check_for_update(
        "3.5.0",
        opener=force_opener,
        cache_path=cache_path,
        force=True,
        now=1000.0 + DEFAULT_CACHE_TTL_SECONDS + 2,
    )
    assert forced.latest_version == "3.6.0"
    assert len(force_opener.requests) == 1


def test_check_for_update_cache_ignores_corrupt_and_records_atom_source(tmp_path):
    cache_path = tmp_path / "update_cache.json"
    cache_path.write_text("{corrupt", encoding="utf-8")
    opener = FakeOpener({GITHUB_LATEST_API: json.dumps(_release_payload("v3.6.0")).encode("utf-8")})
    info = check_for_update("3.5.0", opener=opener, cache_path=cache_path, now=2000.0)
    assert info.latest_version == "3.6.0"
    assert len(opener.requests) == 1
    loaded = load_update_cache(cache_path, "3.5.0")
    assert loaded is not None and loaded[2] == "api"

    # Atom fallback success is cached with source=atom and reused without network.
    atom_cache = tmp_path / "atom_cache.json"
    atom_opener = FakeOpener(
        {
            GITHUB_LATEST_API: urllib.error.HTTPError(GITHUB_LATEST_API, 429, "rate", {}, None),
            GITHUB_ATOM_FEED: _atom_feed("v3.6.0"),
        }
    )
    atom_info = check_for_update("3.5.0", opener=atom_opener, cache_path=atom_cache, now=3000.0)
    assert atom_info.latest_version == "3.6.0"
    assert len(atom_opener.requests) == 2
    atom_loaded = load_update_cache(atom_cache, "3.5.0")
    assert atom_loaded is not None and atom_loaded[2] == "atom"

    reuse_opener = FakeOpener({})
    reused = check_for_update("3.5.0", opener=reuse_opener, cache_path=atom_cache, now=3000.0 + 10)
    assert reused.latest_version == "3.6.0"
    assert len(reuse_opener.requests) == 0
