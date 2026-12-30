"""GitHub release update checking, downloading and checksum verification (Qt-free)."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import logging
import math
import os
import platform as _platform
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from qtracker import __version__
from qtracker.core.errors import OperationCancelled, UpdateError

GITHUB_REPO = "alchemist1234/QTracker2"
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
GITHUB_LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_ATOM_FEED = f"https://github.com/{GITHUB_REPO}/releases.atom"
GITHUB_DOWNLOAD_BASE = f"https://github.com/{GITHUB_REPO}/releases/download"
UPDATE_CACHE_SCHEMA_VERSION = 1
DEFAULT_CACHE_TTL_SECONDS = 6 * 60 * 60
_FALLBACK_ERROR_CODES = frozenset({"update_rate_limited", "update_network_error", "update_invalid_response"})

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int | None], None]

_VERSION_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?")


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int = 0
    digest: str = ""


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    tag_name: str = ""
    release_name: str = ""
    notes: str = ""
    html_url: str = GITHUB_RELEASES_PAGE
    published_at: str = ""
    assets: tuple[ReleaseAsset, ...] = ()

    @property
    def has_update(self) -> bool:
        try:
            return is_newer_version(self.latest_version, self.current_version)
        except UpdateError:
            return False

    def asset_for(self, *, system: str | None = None, machine: str | None = None) -> ReleaseAsset | None:
        return select_asset(self.assets, system=system, machine=machine)

    def checksum_asset(self) -> ReleaseAsset | None:
        for asset in self.assets:
            if asset.name.strip().lower() == "sha256sums.txt":
                return asset
        return None


@dataclass(frozen=True)
class DownloadedUpdate:
    path: Path
    asset: ReleaseAsset
    verified: bool


def parse_version(value: str) -> tuple[int, int, int]:
    """Parse a version/tag such as ``v3.6.0`` into a comparable tuple."""
    text = str(value or "").strip()
    if text[:1].lower() == "v":
        text = text[1:]
    match = _VERSION_RE.match(text)
    if not match:
        raise UpdateError(f"无法识别的版本号：{value!r}", code="update_bad_version")
    return tuple(int(part) if part is not None else 0 for part in match.groups())  # type: ignore[return-value]


def is_newer_version(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


def _display_version(value: str) -> str:
    text = str(value or "").strip()
    return text[1:] if text[:1].lower() == "v" else text


def select_asset(
    assets: Iterable[ReleaseAsset],
    *,
    system: str | None = None,
    machine: str | None = None,
) -> ReleaseAsset | None:
    """Pick the installer asset matching the current operating system and CPU."""
    asset_list = list(assets)
    platform_name = (system or sys.platform).lower()
    arch = (machine or _platform.machine()).lower()
    if platform_name.startswith("win"):
        candidates = [
            asset for asset in asset_list if asset.name.lower().endswith(".exe") and "setup" in asset.name.lower()
        ]
        if not candidates:
            candidates = [asset for asset in asset_list if asset.name.lower().endswith(".exe")]
        return candidates[0] if candidates else None
    if platform_name == "darwin":
        dmgs = [asset for asset in asset_list if asset.name.lower().endswith(".dmg")]
        if not dmgs:
            return None
        if arch in ("arm64", "aarch64"):
            tokens = ("arm64", "aarch64")
        elif arch in ("x86_64", "amd64", "x64"):
            tokens = ("x86_64", "x64", "amd64", "intel")
        else:
            tokens = (arch,) if arch else ()
        for asset in dmgs:
            lowered = asset.name.lower()
            if any(token and token in lowered for token in tokens):
                return asset
        for asset in dmgs:
            if "universal" in asset.name.lower():
                return asset
        return dmgs[0]
    return None


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse a ``sha256sum`` style checksum file into ``{filename: digest}``."""
    result: dict[str, str] = {}
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts
        digest = digest.lower()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            continue
        name = name.strip().lstrip("*").strip()
        if not name:
            continue
        base = Path(name.replace("\\", "/")).name
        if base:
            result[base] = digest
    return result


def _lookup_checksum(checksums: dict[str, str], filename: str) -> str | None:
    if filename in checksums:
        return checksums[filename]
    lowered = filename.lower()
    for name, digest in checksums.items():
        if name.lower() == lowered:
            return digest
    return None


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _unlink_quiet(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _reason(exc: BaseException) -> str:
    if isinstance(exc, http.client.IncompleteRead):
        return "连接中断，下载数据不完整"
    reason = getattr(exc, "reason", None)
    if reason:
        return str(reason)
    return str(exc) or type(exc).__name__


def _request(url: str, *, accept: str | None = None) -> urllib.request.Request:
    headers = {"User-Agent": f"QTracker/{__version__}"}
    if accept:
        headers["Accept"] = accept
    return urllib.request.Request(url, headers=headers)


def parse_latest_release(payload: object, current_version: str | None = None) -> UpdateInfo:
    if not isinstance(payload, dict):
        raise UpdateError("GitHub 返回的数据格式无效", code="update_invalid_response")
    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        raise UpdateError("GitHub 返回的数据缺少版本标签", code="update_invalid_response")
    latest_version = _display_version(tag_name)
    parse_version(latest_version)
    assets: list[ReleaseAsset] = []
    for item in payload.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or item.get("url") or "").strip()
        if not name or not url:
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        assets.append(
            ReleaseAsset(
                name=name,
                url=url,
                size=size,
                digest=str(item.get("digest") or ""),
            )
        )
    return UpdateInfo(
        current_version=str(current_version or __version__),
        latest_version=latest_version,
        tag_name=tag_name,
        release_name=str(payload.get("name") or tag_name),
        notes=str(payload.get("body") or ""),
        html_url=str(payload.get("html_url") or GITHUB_RELEASES_PAGE),
        published_at=str(payload.get("published_at") or ""),
        assets=tuple(assets),
    )


def _check_via_api(
    current_version: str,
    *,
    opener=None,
    timeout: float = 15.0,
) -> UpdateInfo:
    open_url = opener or urllib.request.urlopen
    request = _request(GITHUB_LATEST_API, accept="application/vnd.github+json")
    try:
        with open_url(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("尚未发布可用版本", code="update_no_release") from exc
        if exc.code in (403, 429):
            raise UpdateError("GitHub API 访问受限或已超出频率限制，请稍后重试", code="update_rate_limited") from exc
        raise UpdateError(f"GitHub 返回错误（HTTP {exc.code}）", code="update_network_error") from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise UpdateError(f"无法连接 GitHub：{_reason(exc)}", code="update_network_error") from exc
    except ValueError as exc:
        raise UpdateError("GitHub 返回的数据格式无效", code="update_invalid_response") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpdateError("GitHub 返回的数据格式无效", code="update_invalid_response") from exc
    return parse_latest_release(payload, current_version)


class _AtomHTMLText(HTMLParser):
    """Convert release notes HTML from the Atom feed into readable plain text."""

    _BLOCK_TAGS = {
        "p",
        "div",
        "br",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "tr",
        "pre",
        "blockquote",
        "ul",
        "ol",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "li":
            self._parts.append("\n- ")
        elif tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        result: list[str] = []
        blank = False
        for line in lines:
            if line:
                if result and blank:
                    result.append("")
                result.append(line)
                blank = False
            else:
                blank = bool(result)
        return "\n".join(result).strip()


def _atom_content_to_text(value: str) -> str:
    parser = _AtomHTMLText()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        return str(value or "").strip()
    return parser.text()


def _atom_local_name(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _fallback_release_assets(tag_name: str, latest_version: str) -> tuple[ReleaseAsset, ...]:
    """Build predictable GitHub download URLs when asset metadata is unavailable."""
    names = (
        f"QTracker-Setup-{latest_version}.exe",
        f"QTracker-{latest_version}-arm64.dmg",
        f"QTracker-{latest_version}-x86_64.dmg",
        "SHA256SUMS.txt",
    )
    tag_part = urllib.parse.quote(tag_name, safe="")
    return tuple(
        ReleaseAsset(
            name=name,
            url=f"{GITHUB_DOWNLOAD_BASE}/{tag_part}/{urllib.parse.quote(name, safe='')}",
        )
        for name in names
    )


def parse_atom_feed(data: bytes | str, current_version: str | None = None) -> UpdateInfo:
    """Parse GitHub's releases Atom feed (fallback when the REST API is limited)."""
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UpdateError("GitHub Atom 源数据格式无效", code="update_invalid_response") from exc
    else:
        text = str(data or "")
    try:
        root = ET.fromstring(text.strip())
    except ET.ParseError as exc:
        raise UpdateError("GitHub Atom 源数据格式无效", code="update_invalid_response") from exc
    entries = [child for child in list(root) if _atom_local_name(child.tag) == "entry"]
    for entry in entries:
        tag_name = ""
        html_url = ""
        entry_id = ""
        title = ""
        notes = ""
        published = ""
        for child in entry:
            name = _atom_local_name(child.tag)
            if name == "link":
                href = str(child.attrib.get("href") or "").strip()
                if href and "/releases/tag/" in href:
                    tag_name = urllib.parse.unquote(href.split("/releases/tag/", 1)[1].strip("/"))
                    html_url = href
            elif name == "id":
                entry_id = str(child.text or "").strip()
            elif name == "title":
                title = str(child.text or "").strip()
            elif name in ("updated", "published"):
                published = str(child.text or "").strip() or published
            elif name in ("content", "summary"):
                notes = _atom_content_to_text(str(child.text or ""))
        if not tag_name and entry_id:
            tag_name = entry_id.rsplit("/", 1)[-1]
        if not tag_name and title:
            tag_name = title
        if not tag_name:
            continue
        latest_version = _display_version(tag_name)
        try:
            parse_version(latest_version)
        except UpdateError:
            continue
        if not html_url:
            html_url = f"https://github.com/{GITHUB_REPO}/releases/tag/{urllib.parse.quote(tag_name, safe='')}"
        return UpdateInfo(
            current_version=str(current_version or __version__),
            latest_version=latest_version,
            tag_name=tag_name,
            release_name=title or tag_name,
            notes=notes,
            html_url=html_url,
            published_at=published,
            assets=_fallback_release_assets(tag_name, latest_version),
        )
    raise UpdateError("尚未发布可用版本", code="update_no_release")


def _check_via_atom(
    current_version: str,
    *,
    opener=None,
    timeout: float = 15.0,
) -> UpdateInfo:
    open_url = opener or urllib.request.urlopen
    request = _request(GITHUB_ATOM_FEED, accept="application/atom+xml, application/xml;q=0.9, */*;q=0.8")
    try:
        with open_url(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"GitHub Atom 源返回错误（HTTP {exc.code}）", code="update_network_error") from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise UpdateError(f"无法连接 GitHub：{_reason(exc)}", code="update_network_error") from exc
    return parse_atom_feed(raw, current_version)


def _info_to_cache_dict(info: UpdateInfo) -> dict:
    return {
        "latest_version": info.latest_version,
        "tag_name": info.tag_name,
        "release_name": info.release_name,
        "notes": info.notes,
        "html_url": info.html_url,
        "published_at": info.published_at,
        "assets": [
            {
                "name": asset.name,
                "url": asset.url,
                "size": asset.size,
                "digest": asset.digest,
            }
            for asset in info.assets
        ],
    }


def save_update_cache(
    cache_path: str | Path,
    info: UpdateInfo,
    *,
    checked_at: float | None = None,
    source: str = "api",
) -> Path:
    """Write the cached release metadata atomically."""
    path = Path(cache_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": UPDATE_CACHE_SCHEMA_VERSION,
        "checked_at": float(checked_at if checked_at is not None else time.time()),
        "source": str(source),
        "release": _info_to_cache_dict(info),
    }
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    except BaseException:
        _unlink_quiet(tmp_path)
        raise
    return path


def load_update_cache(
    cache_path: str | Path,
    current_version: str | None = None,
) -> tuple[UpdateInfo, float, str] | None:
    """Load cached release metadata, ignoring corrupt/legacy cache files."""
    try:
        payload = json.loads(Path(cache_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("schema_version") != UPDATE_CACHE_SCHEMA_VERSION:
        return None
    try:
        checked_at = float(payload.get("checked_at"))
        if not math.isfinite(checked_at):
            return None
        release = payload.get("release")
        if not isinstance(release, dict):
            return None
        latest_version = _display_version(str(release.get("latest_version") or release.get("tag_name") or ""))
        parse_version(latest_version)
        tag_name = str(release.get("tag_name") or f"v{latest_version}")
        assets: list[ReleaseAsset] = []
        for item in release.get("assets") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            url = str(item.get("url") or "").strip()
            if not name or not url:
                continue
            try:
                size = int(item.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            assets.append(
                ReleaseAsset(
                    name=name,
                    url=url,
                    size=size,
                    digest=str(item.get("digest") or ""),
                )
            )
        info = UpdateInfo(
            current_version=str(current_version or __version__),
            latest_version=latest_version,
            tag_name=tag_name,
            release_name=str(release.get("release_name") or tag_name),
            notes=str(release.get("notes") or ""),
            html_url=str(release.get("html_url") or GITHUB_RELEASES_PAGE),
            published_at=str(release.get("published_at") or ""),
            assets=tuple(assets),
        )
    except (TypeError, ValueError, UpdateError):
        return None
    return info, checked_at, str(payload.get("source") or "api")


def check_for_update(
    current_version: str | None = None,
    *,
    opener=None,
    timeout: float = 15.0,
    fallback: bool = True,
    cache_path: str | Path | None = None,
    cache_ttl: float = DEFAULT_CACHE_TTL_SECONDS,
    force: bool = False,
    now: float | None = None,
) -> UpdateInfo:
    """Fetch the latest release with a cache/cooldown and Atom feed fallback.

    Cached results younger than ``cache_ttl`` seconds are returned without any
    network request unless ``force`` is true. If the GitHub REST API is rate
    limited or temporarily unavailable, the public releases Atom feed is used
    so public release checks do not depend on the API quota.
    """
    current = str(current_version or __version__)
    checked_now = float(now) if now is not None else time.time()
    if cache_path is not None and not force:
        cached = load_update_cache(cache_path, current_version=current)
        if cached is not None:
            cached_info, checked_at, _source = cached
            age = checked_now - checked_at
            if 0 <= age < cache_ttl:
                return cached_info
    try:
        info = _check_via_api(current, opener=opener, timeout=timeout)
        source = "api"
    except UpdateError as api_error:
        if not fallback or api_error.code not in _FALLBACK_ERROR_CODES:
            raise
        try:
            info = _check_via_atom(current, opener=opener, timeout=timeout)
            source = "atom"
        except UpdateError as atom_error:
            if atom_error.code == "update_no_release":
                raise UpdateError("尚未发布可用版本", code="update_no_release") from atom_error
            raise UpdateError(
                f"{api_error.message}（Atom 回退失败：{atom_error.message}）",
                code=api_error.code,
            ) from atom_error
    if cache_path is not None:
        try:
            save_update_cache(cache_path, info, checked_at=checked_now, source=source)
        except OSError as exc:
            logger.warning("写入更新缓存失败: %s", exc)
    return info


def download_file(
    url: str,
    destination: str | Path,
    *,
    progress: ProgressCallback | None = None,
    cancel=None,
    opener=None,
    timeout: float = 30.0,
    chunk_size: int = 256 * 1024,
) -> Path:
    """Download ``url`` atomically to ``destination`` with optional progress/cancel."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    part_path = destination.with_name(destination.name + ".part")
    open_url = opener or urllib.request.urlopen
    request = _request(url, accept="application/octet-stream")
    try:
        if cancel is not None and cancel.is_set():
            raise OperationCancelled("更新下载已取消")
        with open_url(request, timeout=timeout) as response:
            headers = getattr(response, "headers", None)
            total_header = None
            if headers is not None:
                try:
                    total_header = headers.get("Content-Length")
                except Exception:
                    total_header = None
            try:
                total = int(total_header) if total_header else None
            except (TypeError, ValueError):
                total = None
            downloaded = 0
            if progress is not None:
                progress(0, total)
            with part_path.open("wb") as fh:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise OperationCancelled("更新下载已取消")
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress is not None:
                        progress(downloaded, total)
        os.replace(part_path, destination)
        return destination
    except OperationCancelled:
        _unlink_quiet(part_path)
        raise
    except urllib.error.HTTPError as exc:
        _unlink_quiet(part_path)
        raise UpdateError(f"下载失败（HTTP {exc.code}）", code="update_download_error") from exc
    except UpdateError:
        _unlink_quiet(part_path)
        raise
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        _unlink_quiet(part_path)
        raise UpdateError(f"下载失败：{_reason(exc)}", code="update_download_error") from exc
    except BaseException:
        _unlink_quiet(part_path)
        raise


def fetch_checksums(info: UpdateInfo, *, opener=None, timeout: float = 15.0) -> dict[str, str]:
    """Fetch and parse ``SHA256SUMS.txt`` from the release assets."""
    checksum_asset = info.checksum_asset()
    if checksum_asset is None:
        return {}
    open_url = opener or urllib.request.urlopen
    request = _request(checksum_asset.url, accept="application/octet-stream")
    try:
        with open_url(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise UpdateError(f"下载校验文件失败：{_reason(exc)}", code="update_checksum_error") from exc
    return parse_sha256sums(text)


def _digest_from_asset(asset: ReleaseAsset) -> str | None:
    digest = str(asset.digest or "").strip().lower()
    if digest.startswith("sha256:"):
        candidate = digest.split(":", 1)[1].strip()
        if len(candidate) == 64 and all(ch in "0123456789abcdef" for ch in candidate):
            return candidate
    return None


def verify_update_file(
    path: str | Path,
    asset: ReleaseAsset,
    info: UpdateInfo,
    *,
    opener=None,
    timeout: float = 15.0,
) -> bool:
    """Verify a downloaded asset. Returns False when the release provides no checksum."""
    path = Path(path)
    expected = _digest_from_asset(asset)
    if not expected:
        checksums = fetch_checksums(info, opener=opener, timeout=timeout)
        expected = _lookup_checksum(checksums, asset.name)
    if not expected:
        return False
    actual = sha256_file(path)
    if actual.lower() != expected.lower():
        _unlink_quiet(path)
        raise UpdateError("下载的文件校验失败（SHA-256 不匹配）", code="update_checksum_mismatch")
    return True


def download_update(
    info: UpdateInfo,
    destination_dir: str | Path,
    *,
    asset: ReleaseAsset | None = None,
    system: str | None = None,
    machine: str | None = None,
    progress: ProgressCallback | None = None,
    cancel=None,
    opener=None,
    timeout: float = 30.0,
    checksum_timeout: float = 15.0,
) -> DownloadedUpdate:
    """Download the matching installer and verify its checksum when available."""
    selected = asset or info.asset_for(system=system, machine=machine)
    if selected is None:
        raise UpdateError("此平台暂无可用的安装包", code="update_no_asset")
    safe_name = Path(selected.name).name
    if not safe_name:
        raise UpdateError("安装包文件名无效", code="update_invalid_response")
    path = download_file(
        selected.url,
        Path(destination_dir) / safe_name,
        progress=progress,
        cancel=cancel,
        opener=opener,
        timeout=timeout,
    )
    try:
        verified = verify_update_file(
            path,
            selected,
            info,
            opener=opener,
            timeout=checksum_timeout,
        )
    except Exception:
        _unlink_quiet(path)
        raise
    return DownloadedUpdate(path=path, asset=selected, verified=verified)
