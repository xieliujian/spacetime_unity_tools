"""把本地 Git CDN 快照镜像到腾讯云 COS。

本地 Git 仓库是 Upload 的版本分配和校验入口，``localpatchserver`` 从它提供局域网下载；
COS 保存同一版本的增量对象、完整清单和改写为绝对基础地址的入口。镜像按对象、私有来源
记录、最后入口的顺序执行，回读不一致时不会切换公开入口。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

from core.errors import CompatibilityError, PublishError
from core.platforms import BuildPlatform
from ports.cos_storage import CosObjectExistsError, CosObjectGateway, CosObjectHead
from ports.git_repository import GitBranchRef, GitRepositoryGateway
from release.version_layout import build_version_entry

from resource_hotupdate.layout import (
    entry_path,
    platform_directory_name,
    version_directory_path,
)
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.release_metadata import ReleaseMetadata

_PLATFORMS = (BuildPlatform.ANDROID, BuildPlatform.IOS, BuildPlatform.WEBGL)
_VERSION_DIRECTORY_PATTERN = re.compile(r"^version_([1-9][0-9]*)$")
_PUBLIC_CACHE_CONTROL = "public, max-age=31536000, immutable"
_ENTRY_CACHE_CONTROL = "no-cache, no-store, must-revalidate"
_PRIVATE_CACHE_CONTROL = "private, no-store"
_ENTRY_KEYS = frozenset({"encoding", "file_list_base_url", "file_list_no", "schema_version"})
_MAX_MANIFEST_BYTES = 64 * 1024 * 1024
_INT32_MAX = 2**31 - 1


@dataclass(frozen=True, slots=True)
class CosMirrorResult:
    """一次镜像完成后的版本、入口与新增对象统计。"""

    platform: BuildPlatform
    file_list_no: int
    entry_url: str
    uploaded_keys: tuple[str, ...]
    reused_keys: tuple[str, ...]


def _sha256(content: bytes) -> str:
    """返回字节内容的小写 SHA256。"""
    return hashlib.sha256(content).hexdigest()


def _validate_base_url(value: str) -> str:
    """校验客户端基础地址为无凭据、查询和片段的绝对 HTTP(S) URL。"""
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("COS file_list_base_url 非法")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("COS file_list_base_url 必须是无凭据、查询和片段的绝对 HTTP(S) 地址")
    return value.rstrip("/")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """拒绝入口 JSON 中的重复字段。"""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"入口 JSON 存在重复字段: {key}")
        result[key] = value
    return result


def _parse_entry(data: bytes, *, allow_local_path: bool = False) -> tuple[int, str]:
    """严格解析 Git 或 COS 入口的版本和基础地址。"""
    try:
        raw_object: object = json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique_object
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise PublishError("入口 JSON 读取或解析失败") from error
    if not isinstance(raw_object, dict):
        raise PublishError("入口顶层必须是对象")
    raw = cast(dict[str, object], raw_object)
    version = raw.get("file_list_no")
    if (
        frozenset(raw) != _ENTRY_KEYS
        or raw.get("encoding") != "utf-8"
        or raw.get("schema_version") != 1
        or not isinstance(version, int)
        or isinstance(version, bool)
        or not 1 <= version <= _INT32_MAX
        or not isinstance(raw.get("file_list_base_url"), str)
    ):
        raise PublishError("入口字段或版本不符合协议")
    raw_base_url = cast(str, raw["file_list_base_url"])
    is_local_path = allow_local_path and raw_base_url.startswith("/hotupdate/")
    base_url = raw_base_url.rstrip("/") if is_local_path else _validate_base_url(raw_base_url)
    return version, base_url


def _parse_manifest(data: bytes, version: int) -> HotUpdateFileList:
    """严格解析单成员完整清单 zip。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data), mode="r") as archive:
            members = archive.infolist()
            if len(members) != 1 or members[0].filename != "file_list.txt":
                raise PublishError("清单 zip 必须且只能包含 file_list.txt")
            member = members[0]
            if member.is_dir() or member.file_size > _MAX_MANIFEST_BYTES:
                raise PublishError("清单 zip 成员类型或解压大小非法")
            manifest_bytes = archive.read(member)
    except PublishError:
        raise
    except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as error:
        raise PublishError("清单 zip 读取失败") from error
    try:
        return HotUpdateFileList.parse(manifest_bytes, expected_list_version=version)
    except (CompatibilityError, UnicodeDecodeError) as error:
        raise PublishError("完整清单协议校验失败") from error


def _entry_url(platform: BuildPlatform, base_url: str) -> str:
    """由平台基础地址推导同一主机的入口 URL。"""
    parsed = urlsplit(base_url)
    path = parsed.path.rstrip("/")
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    directory_name = platform_directory_name(platform)
    return f"{parsed.scheme}://{parsed.netloc}{parent}/versions/{directory_name}/entry.json"


def _metadata_key(platform: BuildPlatform, version: int) -> str:
    """返回与 GitHub CDN 目录一致的来源记录键。"""
    return f"{version_directory_path(platform, version)}/release.json"


def _verify_head(gateway: CosObjectGateway, key: str, content: bytes) -> None:
    """回读对象大小与 SHA256，拒绝静默截断或内容变化。"""
    remote = gateway.head(key)
    digest = _sha256(content)
    if remote is None or remote.size != len(content) or remote.sha256 != digest:
        raise PublishError(f"COS 回读校验失败: {key}")


def _put_idempotent(
    gateway: CosObjectGateway,
    key: str,
    content: bytes,
    *,
    cache_control: str,
    forbid_overwrite: bool,
    uploaded: list[str],
    reused: list[str],
) -> None:
    """上传对象；仅当同名同内容且由本次任务重试时按幂等成功处理。"""
    digest = _sha256(content)
    if forbid_overwrite:
        existing_head = gateway.head(key)
        if existing_head is not None:
            if existing_head.size == len(content) and existing_head.sha256 == digest:
                reused.append(key)
                return
            raise PublishError(f"COS 已存在不同内容的不可变对象: {key}")
    try:
        result: CosObjectHead = gateway.put_bytes(
            key,
            content,
            sha256=digest,
            cache_control=cache_control,
            forbid_overwrite=forbid_overwrite,
        )
    except CosObjectExistsError as error:
        existing_head = gateway.head(key)
        if existing_head is None or existing_head.size != len(content) or existing_head.sha256 != digest:
            raise PublishError(f"COS 已存在不同内容的不可变对象: {key}") from error
        reused.append(key)
    else:
        if result.size != len(content) or result.sha256 != digest:
            raise PublishError(f"COS 上传回执不一致: {key}")
        uploaded.append(key)
    _verify_head(gateway, key, content)


def _upload_version_directory(
    gateway: CosObjectGateway,
    version_dir: Path,
    platform: BuildPlatform,
    version: int,
    *,
    uploaded: list[str],
    reused: list[str],
) -> ReleaseMetadata:
    """把一个已由本地发布器校验的版本目录映射到公开对象和私有记录。"""
    if version_dir.is_symlink() or not version_dir.is_dir():
        directory_name = platform_directory_name(platform)
        raise PublishError(f"本地 CDN 版本目录不存在: {directory_name}/version_{version}")
    release_path = version_dir / "release.json"
    manifest_file = version_dir / "file_list.txt.zip"
    if not release_path.is_file() or not manifest_file.is_file():
        raise PublishError(f"本地 CDN 版本缺少来源记录或完整清单: version_{version}")
    try:
        metadata = ReleaseMetadata.from_json_bytes(release_path.read_bytes())
    except (OSError, ValueError) as error:
        raise PublishError(f"本地 CDN 来源记录非法: version_{version}") from error
    if metadata.platform != platform or metadata.file_list_no != version:
        raise PublishError(f"本地 CDN 来源记录与目录不一致: version_{version}")
    _parse_manifest(manifest_file.read_bytes(), version)

    files = sorted(path for path in version_dir.rglob("*") if path.is_file())
    for path in files:
        if path.is_symlink():
            raise PublishError("本地 CDN 版本目录不允许符号链接")
        relative = path.relative_to(version_dir).as_posix()
        content = path.read_bytes()
        if relative == "release.json":
            key = _metadata_key(platform, version)
            cache_control = _PRIVATE_CACHE_CONTROL
            forbid_overwrite = True
        else:
            key = f"{version_directory_path(platform, version)}/{relative}"
            cache_control = _PUBLIC_CACHE_CONTROL
            forbid_overwrite = True
        _put_idempotent(
            gateway,
            key,
            content,
            cache_control=cache_control,
            forbid_overwrite=forbid_overwrite,
            uploaded=uploaded,
            reused=reused,
        )
    return metadata


def _activate_entry(
    gateway: CosObjectGateway,
    platform: BuildPlatform,
    version: int,
    base_url: str,
) -> bytes:
    """验证 COS 当前版本不回退后，再以确定性入口字节最后切换。"""
    key = entry_path(platform)
    current = gateway.get_bytes(key)
    if current is not None:
        current_version, _ = _parse_entry(current)
        if current_version > version:
            raise PublishError("COS 当前入口版本高于本次镜像版本，拒绝回退")
    target = build_version_entry(key, base_url, version).content
    if current == target:
        return target
    digest = _sha256(target)
    gateway.put_bytes(
        key,
        target,
        sha256=digest,
        cache_control=_ENTRY_CACHE_CONTROL,
        forbid_overwrite=False,
    )
    if gateway.get_bytes(key) != target:
        raise PublishError("COS 入口切换后回读不一致")
    return target


def _rollback(gateway: CosObjectGateway, keys: list[str]) -> None:
    """入口未切换时尽力删除本次新写入对象。"""
    for key in reversed(keys):
        try:
            gateway.delete(key)
        except Exception:
            # 清理失败不得覆盖真正的发布异常；未切换入口使这些对象保持不可达。
            continue


def mirror_published_release(
    platform: BuildPlatform,
    local_cdn: GitBranchRef,
    expected_commit: str,
    file_list_base_url: str,
    *,
    gateway: CosObjectGateway,
    git_gateway: GitRepositoryGateway,
    workspace_root: Path,
) -> CosMirrorResult:
    """把本地 Git CDN 当前活动版本镜像到 COS，供运行时候选下载。"""
    if platform not in _PLATFORMS:
        raise ValueError("COS 镜像只支持 Android、iOS、WebGL")
    base_url = _validate_base_url(file_list_base_url)
    workspace_root.mkdir(parents=True, exist_ok=True)
    entry_key = entry_path(platform)
    with tempfile.TemporaryDirectory(dir=workspace_root, prefix=f".cos-mirror-{platform.value}-") as temporary:
        checkout = git_gateway.checkout_branch(local_cdn, Path(temporary) / "cdn")
        if checkout.commit != expected_commit:
            raise PublishError("本地 CDN 在镜像期间发生变化，请重试本次 Upload")
        local_entry = checkout.root / entry_key
        try:
            entry_bytes = local_entry.read_bytes()
        except OSError as error:
            raise PublishError("本地 CDN 缺少当前平台入口") from error
        version, _ = _parse_entry(entry_bytes, allow_local_path=True)
        uploaded: list[str] = []
        reused: list[str] = []
        entry_updated = False
        try:
            _upload_version_directory(
                gateway,
                checkout.root / version_directory_path(platform, version),
                platform,
                version,
                uploaded=uploaded,
                reused=reused,
            )
            # 所有版本对象及私有记录完成回读后，入口才允许指向该版本。
            previous_entry = gateway.get_bytes(entry_key)
            if gateway.get_bytes(entry_key) != previous_entry:
                raise PublishError("COS 入口在镜像准备期间发生变化，请重试")
            target_entry = build_version_entry(entry_key, base_url, version).content
            # 进入入口写入阶段后不再删除对象，避免入口已生效但回读异常时破坏版本。
            entry_updated = True
            if previous_entry != target_entry:
                _activate_entry(gateway, platform, version, base_url)
        except Exception:
            if not entry_updated:
                _rollback(gateway, uploaded)
            raise
        return CosMirrorResult(
            platform=platform,
            file_list_no=version,
            entry_url=_entry_url(platform, base_url),
            uploaded_keys=tuple(uploaded),
            reused_keys=tuple(reused),
        )


def import_git_cdn_checkout(
    source_root: Path,
    public_base_urls: dict[BuildPlatform, str],
    *,
    gateway: CosObjectGateway,
) -> tuple[CosMirrorResult, ...]:
    """一次性导入本地旧 ``res_cdn`` 工作副本，保留全部版本目录并最后切换入口。"""
    if not source_root.is_dir():
        raise PublishError("待导入的本地 CDN 工作副本不存在")
    uploaded: list[str] = []
    reused: list[str] = []
    pending_entries: list[tuple[BuildPlatform, int, str, str]] = []
    entry_updated = False
    try:
        for platform in _PLATFORMS:
            if platform not in public_base_urls:
                continue
            base_url = _validate_base_url(public_base_urls[platform])
            entry_file = source_root / entry_path(platform)
            if not entry_file.is_file():
                continue
            active_version, _ = _parse_entry(entry_file.read_bytes(), allow_local_path=True)
            platform_root = source_root / platform_directory_name(platform)
            versions = sorted(
                int(match.group(1))
                for path in platform_root.iterdir()
                if path.is_dir() and (match := _VERSION_DIRECTORY_PATTERN.fullmatch(path.name))
            )
            if active_version not in versions:
                raise PublishError(f"本地入口版本不在版本目录中: {active_version}")
            for version in versions:
                _upload_version_directory(
                    gateway,
                    source_root / version_directory_path(platform, version),
                    platform,
                    version,
                    uploaded=uploaded,
                    reused=reused,
                )
            pending_entries.append((platform, active_version, base_url, _entry_url(platform, base_url)))

        # 任一平台开始切换入口后，任一入口都可能已生效，不再回滚已上传对象。
        entry_updated = bool(pending_entries)
        for platform, version, base_url, _ in pending_entries:
            current = gateway.get_bytes(entry_path(platform))
            target = build_version_entry(entry_path(platform), base_url, version).content
            if current != target:
                _activate_entry(gateway, platform, version, base_url)
    except Exception:
        if not entry_updated:
            _rollback(gateway, uploaded)
        raise

    return tuple(
        CosMirrorResult(
            platform=platform,
            file_list_no=version,
            entry_url=entry_url,
            uploaded_keys=tuple(uploaded),
            reused_keys=tuple(reused),
        )
        for platform, version, _, entry_url in pending_entries
    )


__all__ = [
    "CosMirrorResult",
    "_parse_entry",
    "import_git_cdn_checkout",
    "mirror_published_release",
]
