"""从平台 BuildRes 生成不可变的增量 version_N 发布目录。

本模块扫描已经固定的 BuildRes 目录，按当前规则压缩配表和依赖库，计算传输大小与
原始文件 MD5，只把新增或变化的资源写入 ``version_N``，未变化行继续引用历史目录，
并生成包含全部当前资源的 ``file_list.txt.zip``。它不连接 Git、Jenkins、GitHub 或
CDN；所有写入只发生在调用方指定的 CDN 根目录内。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from compatibility.file_list_dto import FileListRow, create_file_list_row
from core.platforms import BuildPlatform

from resource_hotupdate.layout import (
    _validate_relative_path,
    object_url,
    platform_directory_name,
    version_directory_name,
    version_directory_path,
)
from resource_hotupdate.protocol import HotUpdateFileList

_MANIFEST_MEMBER_NAME = "file_list.txt"
_MANIFEST_ZIP_NAME = "file_list.txt.zip"
_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
_COPY_BUFFER_SIZE = 1024 * 1024
_SKIPPED_DIRECTORY_NAMES = frozenset({".git", ".github", ".svn"})
_SKIPPED_FILE_NAMES = frozenset(
    {
        ".DS_Store",
        ".git",
        ".gitattributes",
        ".gitignore",
        ".gitkeep",
        ".gitmodules",
        "README.md",
        "appconfig.json",
        "hotupdate.json",
        "internal_file_list.txt",
    }
)


@dataclass(frozen=True, slots=True)
class SnapshotFile:
    """当前完整清单中的一个资源及其实际对象版本来源。"""

    logical_path: str
    transfer_path: str
    file_size: int
    file_md5: str
    compressed: bool
    file_version: int
    file_url: str
    reused: bool


@dataclass(frozen=True, slots=True)
class PreparedVersionSnapshot:
    """已写入 CDN 根目录的增量版本目录与当前完整清单。"""

    platform: BuildPlatform
    file_list_no: int
    relative_version_dir: str
    version_dir: Path
    files: tuple[SnapshotFile, ...]
    manifest: HotUpdateFileList


@dataclass(frozen=True, slots=True)
class _ScannedSource:
    """扫描 BuildRes 后得到的单文件不可变输入描述。"""

    logical_path: str
    source_path: Path
    transfer_path: str
    file_md5: str
    compressed: bool


def _md5_file(path: Path) -> str:
    """流式计算原始文件 MD5。

    参数：
        path: 待读取文件路径。

    返回：
        32 位小写十六进制 MD5。

    异常：
        文件读取失败时由标准库抛出 ``OSError``。

    约束与副作用：
        只读文件，使用固定缓冲区，不将大文件整体载入内存。
    """
    digest = hashlib.md5()
    with path.open("rb") as stream:
        while True:
            block = stream.read(_COPY_BUFFER_SIZE)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _should_skip_file(source_root: Path, path: Path) -> bool:
    """判断文件是否属于仓库元数据或构建辅助数据。

    参数：
        source_root: BuildRes 根目录。
        path: 候选源文件。

    返回：
        应排除时返回 ``True``。

    异常：
        无。

    约束与副作用：
        纯路径判断；只排除仓库和 Unity 构建辅助文件。
    """
    name = path.name
    relative = path.relative_to(source_root)
    if name in _SKIPPED_FILE_NAMES:
        return True
    if name.endswith(".meta") or name.endswith(".manifest"):
        return True
    if relative.parts and relative.parts[0] in _SKIPPED_DIRECTORY_NAMES:
        return True
    return False


def _should_compress(logical_path: str) -> bool:
    """按当前发布规则判断是否压缩传输。

    参数：
        logical_path: 相对于 BuildRes 根的逻辑路径。

    返回：
        ``config/`` 文件和根目录 ``assetbundledb*.txt`` 返回 ``True``。

    异常：
        无。

    约束与副作用：
        纯路径判断，与客户端 zip 解压规则配套。
    """
    if logical_path.startswith("config/"):
        return True
    name = logical_path.rsplit("/", 1)[-1]
    is_root_file = "/" not in logical_path
    is_dependency_database = name.startswith("assetbundledb") and name.endswith(".txt")
    return is_root_file and is_dependency_database


def _scan_source(source_dir: Path) -> tuple[_ScannedSource, ...]:
    """扫描固定 BuildRes 并计算全部发布路径和 MD5。

    参数：
        source_dir: 已解析的 BuildRes 根目录。

    返回：
        按逻辑路径 UTF-8 字节序排序的扫描结果。

    异常：
        发现符号链接或非法路径关系时抛出 ``ValueError``。

    约束与副作用：
        只读源目录；不创建临时文件。
    """
    scanned: list[_ScannedSource] = []
    seen_transfer_paths: set[str] = set()
    for root, directory_names, file_names in os.walk(source_dir):
        root_path = Path(root)
        directory_names[:] = sorted(
            name for name in directory_names if name not in _SKIPPED_DIRECTORY_NAMES
        )
        for directory_name in directory_names:
            directory_path = root_path / directory_name
            if directory_path.is_symlink():
                raise ValueError(f"BuildRes 不允许符号链接目录: {directory_path}")
        for file_name in sorted(file_names):
            file_path = root_path / file_name
            if file_path.is_symlink():
                raise ValueError(f"BuildRes 不允许符号链接文件: {file_path}")
            if _should_skip_file(source_dir, file_path):
                continue
            relative_path = file_path.relative_to(source_dir)
            if any(part in {"", ".", ".."} for part in relative_path.parts):
                raise ValueError(f"BuildRes 文件路径非法: {file_path}")
            logical_path = _validate_relative_path(relative_path.as_posix())
            compressed = _should_compress(logical_path)
            transfer_path = logical_path + ".zip" if compressed else logical_path
            if transfer_path in seen_transfer_paths:
                raise ValueError(f"BuildRes 传输路径冲突: {transfer_path}")
            seen_transfer_paths.add(transfer_path)
            file_md5 = _md5_file(file_path)
            scanned.append(
                _ScannedSource(
                    logical_path=logical_path,
                    source_path=file_path,
                    transfer_path=transfer_path,
                    file_md5=file_md5,
                    compressed=compressed,
                )
            )
    scanned.sort(key=lambda item: item.logical_path.encode("utf-8"))
    return tuple(scanned)


def _zip_info(name: str, compression: int) -> zipfile.ZipInfo:
    """构造固定时间和权限的确定性 zip 条目信息。

    参数：
        name: 压缩包内成员路径。
        compression: ``zipfile`` 压缩算法常量。

    返回：
        固定元数据的 ``ZipInfo``。

    异常：
        无。

    约束与副作用：
        纯内存构造；不继承当前时间和文件系统权限。
    """
    info = zipfile.ZipInfo(filename=name, date_time=_ZIP_TIMESTAMP)
    info.compress_type = compression
    info.create_system = 3
    info.external_attr = (0o100644 & 0xFFFF) << 16
    return info


def _write_zip_file(source_path: Path, target_path: Path, member_name: str) -> None:
    """把单个原始文件压缩为确定性 zip 对象。

    参数：
        source_path: 原始文件路径。
        target_path: 目标 zip 路径。
        member_name: 压缩包内成员名称，使用客户端逻辑路径。

    返回：
        无。

    异常：
        创建、读取或写入失败时由标准库抛出 ``OSError`` / ``zipfile.BadZipFile``。

    约束与副作用：
        流式复制源文件，固定时间戳、权限与成员顺序。
    """
    info = _zip_info(member_name, zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(target_path, mode="w") as archive:
        with archive.open(info, mode="w") as target, source_path.open("rb") as source:
            shutil.copyfileobj(source, target, length=_COPY_BUFFER_SIZE)


def _write_zip_bytes(target_path: Path, member_name: str, data: bytes) -> None:
    """把内存 bytes 写成确定性单成员 zip。

    参数：
        target_path: 目标 zip 路径。
        member_name: 压缩包内成员名称。
        data: 待压缩字节。

    返回：
        无。

    异常：
        创建或写入失败时由标准库抛出 ``OSError`` / ``zipfile.BadZipFile``。

    约束与副作用：
        固定时间戳、权限和压缩级别。
    """
    info = _zip_info(member_name, zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(target_path, mode="w") as archive:
        archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _validate_reused_object(
    cdn_root: Path,
    platform: BuildPlatform,
    row: FileListRow,
    transfer_path: str,
    compressed: bool,
) -> None:
    """验证未变化行引用的历史对象存在且大小、原始 MD5 正确。

    参数：
        cdn_root: CDN 仓库检出根目录。
        platform: Android 或 iOS。
        row: 上一清单中复用的协议行。
        transfer_path: 该行历史传输相对路径。
        compressed: 该传输对象是否为单成员 zip。

    返回：
        无。

    异常：
        历史对象缺失、类型非法、大小错误或 MD5 不匹配时抛出 ``ValueError``。

    约束与副作用：
        只读历史版本对象；历史对象缺失时禁止生成引用它的新清单。
    """
    relative_version = f"{platform_directory_name(platform)}/{version_directory_name(row.file_version)}"
    object_path = cdn_root / relative_version / transfer_path
    if object_path.is_symlink() or not object_path.is_file():
        raise ValueError(f"历史对象不存在或不是普通文件: {row.file_url}")
    actual_size = object_path.stat().st_size
    if actual_size != row.file_size:
        raise ValueError(f"历史对象大小不匹配: {row.file_url}")
    digest = hashlib.md5()
    if compressed:
        try:
            with zipfile.ZipFile(object_path, mode="r") as archive:
                members = archive.infolist()
                if len(members) != 1 or members[0].filename != row.file_name:
                    raise ValueError(f"历史对象 zip 成员不匹配: {row.file_url}")
                with archive.open(members[0], mode="r") as stream:
                    while True:
                        block = stream.read(_COPY_BUFFER_SIZE)
                        if not block:
                            break
                        digest.update(block)
        except (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
            raise ValueError(f"历史对象 zip 无法读取: {row.file_url}") from exc
    else:
        with object_path.open("rb") as stream:
            while True:
                block = stream.read(_COPY_BUFFER_SIZE)
                if not block:
                    break
                digest.update(block)
    if digest.hexdigest() != row.file_md5:
        raise ValueError(f"历史对象 MD5 不匹配: {row.file_url}")


def _materialize_snapshot(
    scanned_files: tuple[_ScannedSource, ...],
    staging_dir: Path,
    cdn_root: Path,
    platform: BuildPlatform,
    file_list_no: int,
    previous_file_list: HotUpdateFileList | None,
) -> tuple[tuple[SnapshotFile, ...], HotUpdateFileList]:
    """只把变化对象写入暂存目录并生成引用历史对象的完整清单。

    参数：
        scanned_files: 已排序的扫描文件。
        staging_dir: 空的版本暂存目录。
        cdn_root: 含历史对象目录的 CDN 工作副本根。
        platform: Android 或 iOS。
        file_list_no: 当前正 Int32 版本号。
        previous_file_list: 上一完整清单；首次发布为 ``None``。

    返回：
        最终对象描述和经过严格校验的 ``HotUpdateFileList``。

    异常：
        复制、压缩、校验或清单生成失败时抛出标准异常。

    约束与副作用：
        只在 staging_dir 下写入新增或变化对象；不复制未变化历史对象，也不修改源
        BuildRes。
    """
    snapshot_files: list[SnapshotFile] = []
    protocol_rows: list[FileListRow] = []
    previous_rows = (
        {}
        if previous_file_list is None
        else {row.file_name: row for row in previous_file_list.rows}
    )
    for item in scanned_files:
        old_row = previous_rows.get(item.logical_path)
        if old_row is not None and old_row.file_md5 == item.file_md5:
            compressed_transfer = item.logical_path + ".zip"
            compressed_url = object_url(platform, old_row.file_version, compressed_transfer)
            old_compressed = old_row.file_url == compressed_url
            old_transfer = compressed_transfer if old_compressed else item.logical_path
            if old_transfer == item.transfer_path:
                _validate_reused_object(
                    cdn_root,
                    platform,
                    old_row,
                    old_transfer,
                    old_compressed,
                )
                protocol_rows.append(old_row)
                snapshot_files.append(
                    SnapshotFile(
                        logical_path=item.logical_path,
                        transfer_path=old_transfer,
                        file_size=old_row.file_size,
                        file_md5=old_row.file_md5,
                        compressed=old_compressed,
                        file_version=old_row.file_version,
                        file_url=old_row.file_url,
                        reused=True,
                    )
                )
                continue

        target_path = staging_dir / item.transfer_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if item.compressed:
            _write_zip_file(item.source_path, target_path, item.logical_path)
        else:
            shutil.copyfile(item.source_path, target_path)
        transfer_size = target_path.stat().st_size
        file_url = object_url(platform, file_list_no, item.transfer_path)
        protocol_rows.append(
            create_file_list_row(
                file_name=item.logical_path,
                file_version=file_list_no,
                file_size=transfer_size,
                file_md5=item.file_md5,
                file_url=file_url,
                subpackage_flag=0,
            )
        )
        snapshot_files.append(
            SnapshotFile(
                logical_path=item.logical_path,
                transfer_path=item.transfer_path,
                file_size=transfer_size,
                file_md5=item.file_md5,
                compressed=item.compressed,
                file_version=file_list_no,
                file_url=file_url,
                reused=False,
            )
        )
    manifest = HotUpdateFileList(file_list_no=file_list_no, rows=tuple(protocol_rows))
    manifest_zip_path = staging_dir / _MANIFEST_ZIP_NAME
    _write_zip_bytes(manifest_zip_path, _MANIFEST_MEMBER_NAME, manifest.to_bytes())
    return tuple(snapshot_files), manifest


def create_version_snapshot(
    *,
    source_dir: Path,
    cdn_root: Path,
    platform: BuildPlatform,
    file_list_no: int,
    previous_file_list: HotUpdateFileList | None = None,
) -> PreparedVersionSnapshot:
    """生成一个不可覆盖的增量 version_N 发布目录和完整清单。

    参数：
        source_dir: 已固定的平台 BuildRes 目录。
        cdn_root: CDN 仓库检出根目录。
        platform: Android 或 iOS。
        file_list_no: 本次发布的正 Int32 FileListNo。
        previous_file_list: 上一完整清单；未变化行继续引用历史对象目录。

    返回：
        ``PreparedVersionSnapshot``，包含实际版本目录、完整对象描述和协议清单。

    异常：
        源目录非法、平台或版本非法、历史对象缺失、目标目录已存在、发现符号链接或
        写出失败时抛出 ``ValueError`` / ``FileExistsError`` / ``OSError``。

    约束与副作用：
        在 cdn_root/{platform}/version_N 只创建本次新增或变化对象及完整清单。所有
        写入先进入同父目录下的随机暂存目录，成功后再原子重命名为 version_N；已有
        版本绝不覆盖。
    """
    resolved_source = source_dir.resolve()
    if not resolved_source.is_dir():
        raise ValueError(f"BuildRes 目录不存在: {source_dir}")
    if not isinstance(cdn_root, Path) or not cdn_root.is_absolute():
        raise ValueError("cdn_root 必须是绝对 Path")
    if previous_file_list is not None:
        if not isinstance(previous_file_list, HotUpdateFileList):
            raise TypeError("previous_file_list 必须是 HotUpdateFileList 或 None")
        if previous_file_list.file_list_no >= file_list_no:
            raise ValueError("新版本必须大于上一清单版本")
    relative_version_dir = version_directory_path(platform, file_list_no)
    version_parent = cdn_root / relative_version_dir.rsplit("/", 1)[0]
    directory_name = version_directory_name(file_list_no)
    final_dir = version_parent / directory_name
    if final_dir.exists():
        raise FileExistsError(f"发布版本目录已存在: {final_dir}")

    scanned_files = _scan_source(resolved_source)
    version_parent.mkdir(parents=True, exist_ok=True)
    staging_dir = version_parent / f".{directory_name}.tmp-{uuid4().hex}"
    staging_dir.mkdir()
    try:
        snapshot_files, manifest = _materialize_snapshot(
            scanned_files,
            staging_dir,
            cdn_root,
            platform,
            file_list_no,
            previous_file_list,
        )
        os.replace(staging_dir, final_dir)
    except Exception:
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        raise
    return PreparedVersionSnapshot(
        platform=platform,
        file_list_no=file_list_no,
        relative_version_dir=relative_version_dir,
        version_dir=final_dir,
        files=snapshot_files,
        manifest=manifest,
    )
