"""资源热更新第一层离线发布用例。

本模块读取固定 BuildRes，生成增量 version_N 对象目录和完整清单，写入来源元数据和
版本入口，并把当前完整清单更新到发布状态目录。它只执行本地文件操作，不调用 Git
推送、GitHub、Jenkins 或真实 CDN，供领域测试和后续 Git 适配器共同复用。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from core.platforms import BuildPlatform
from release.version_layout import build_version_entry

from resource_hotupdate.layout import (
    entry_path,
    metadata_path,
    platform_directory_name,
    version_directory_path,
)
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.release_metadata import ReleaseMetadata
from resource_hotupdate.snapshot import PreparedVersionSnapshot, create_version_snapshot


@dataclass(frozen=True, slots=True)
class FileChangeSet:
    """当前完整清单相对上一版本的变化摘要。"""

    added: tuple[str, ...]
    changed: tuple[str, ...]
    unchanged: tuple[str, ...]
    removed: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OfflinePublishRequest:
    """一次离线热更发布的完整输入。"""

    metadata: ReleaseMetadata
    source_dir: Path
    cdn_root: Path
    state_root: Path
    previous_file_list: HotUpdateFileList | None


@dataclass(frozen=True, slots=True)
class OfflinePublishResult:
    """离线发布成功后的确定性路径和变化结果。"""

    snapshot: PreparedVersionSnapshot
    metadata: ReleaseMetadata
    changes: FileChangeSet
    entry_path: Path
    state_manifest_path: Path

    @property
    def version_dir(self) -> Path:
        """返回本次创建的增量对象版本目录。"""
        return self.snapshot.version_dir


def compare_file_lists(
    previous: HotUpdateFileList | None,
    current: HotUpdateFileList,
) -> FileChangeSet:
    """按文件名和原始 MD5 比较前后完整清单。

    参数：
        previous: 上一版本完整清单；首次发布传 ``None``。
        current: 本次完整清单。

    返回：
        新增、变化、未变化和删除文件的有序名称元组。

    异常：
        类型非法时抛出 ``TypeError``。

    约束与副作用：
        纯内存计算；MD5 相同视为未变化，历史或当前 FileUrl 不参与变化判定。
    """
    if previous is not None and not isinstance(previous, HotUpdateFileList):
        raise TypeError("previous 必须是 HotUpdateFileList 或 None")
    if not isinstance(current, HotUpdateFileList):
        raise TypeError("current 必须是 HotUpdateFileList")
    previous_rows = {} if previous is None else {row.file_name: row for row in previous.rows}
    current_rows = {row.file_name: row for row in current.rows}
    added: list[str] = []
    changed: list[str] = []
    unchanged: list[str] = []
    for file_name in sorted(current_rows, key=lambda name: name.encode("utf-8")):
        old_row = previous_rows.get(file_name)
        if old_row is None:
            added.append(file_name)
        elif old_row.file_md5 != current_rows[file_name].file_md5:
            changed.append(file_name)
        else:
            unchanged.append(file_name)
    removed = sorted(
        (name for name in previous_rows if name not in current_rows),
        key=lambda name: name.encode("utf-8"),
    )
    changes = FileChangeSet(
        added=tuple(added),
        changed=tuple(changed),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
    )
    return changes


def _atomic_write(path: Path, data: bytes) -> None:
    """在目标同目录写临时文件后原子替换正式文件。

    参数：
        path: 目标绝对路径。
        data: 完整文件 bytes。

    返回：
        无。

    异常：
        创建目录、写入或替换失败时抛出 ``OSError``。

    约束与副作用：
        成功时只保留目标文件；失败时清理临时文件并保持旧目标。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{uuid4().hex}")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _validate_request(request: OfflinePublishRequest) -> None:
    """校验请求路径、类型和版本单调性。

    参数：
        request: 离线发布请求。

    返回：
        无。

    异常：
        类型、绝对路径、平台或版本关系非法时抛出 ``TypeError`` / ``ValueError``。

    约束与副作用：
        纯校验，不创建目录或文件。
    """
    if not isinstance(request, OfflinePublishRequest):
        raise TypeError("request 必须是 OfflinePublishRequest")
    if not isinstance(request.metadata, ReleaseMetadata):
        raise TypeError("metadata 必须是 ReleaseMetadata")
    if request.metadata.platform not in (
        BuildPlatform.ANDROID,
        BuildPlatform.IOS,
        BuildPlatform.WEBGL,
    ):
        raise ValueError("资源发布只支持 Android、iOS、WebGL")
    if not isinstance(request.source_dir, Path) or not request.source_dir.is_absolute():
        raise ValueError("source_dir 必须是绝对 Path")
    if not isinstance(request.cdn_root, Path) or not request.cdn_root.is_absolute():
        raise ValueError("cdn_root 必须是绝对 Path")
    if not isinstance(request.state_root, Path) or not request.state_root.is_absolute():
        raise ValueError("state_root 必须是绝对 Path")
    previous = request.previous_file_list
    if previous is not None:
        if not isinstance(previous, HotUpdateFileList):
            raise TypeError("previous_file_list 必须是 HotUpdateFileList 或 None")
        if previous.file_list_no >= request.metadata.file_list_no:
            raise ValueError("新 FileListNo 必须大于上一比较基线版本")


def publish_offline(request: OfflinePublishRequest) -> OfflinePublishResult:
    """执行一次本地离线发布并返回可提交结果。

    参数：
        request: 固定 BuildRes、来源元数据、目标仓库根和上一比较基线。

    返回：
        增量版本目录、完整清单、入口、比较状态和变化摘要。

    异常：
        请求非法、版本目录已存在、比较基线不连续或文件写入失败时抛出标准异常。

    约束与副作用：
        写入 ``cdn_root/{platform}/version_N``、``cdn_root/versions/{platform}/
        entry.json`` 和 ``state_root/{platform}/server_file_list.txt``。新版本目录
        只写入新增或变化对象并生成完整清单后才切换入口，最后更新比较状态。
    """
    _validate_request(request)
    metadata = request.metadata
    expected_relative_version = version_directory_path(
        metadata.platform,
        metadata.file_list_no,
    )
    expected_version_dir = request.cdn_root / expected_relative_version
    if expected_version_dir.exists():
        raise FileExistsError(f"发布版本目录已存在: {expected_version_dir}")

    snapshot = create_version_snapshot(
        source_dir=request.source_dir,
        cdn_root=request.cdn_root,
        platform=metadata.platform,
        file_list_no=metadata.file_list_no,
        previous_file_list=request.previous_file_list,
    )
    changes = compare_file_lists(request.previous_file_list, snapshot.manifest)
    metadata_file = snapshot.version_dir / "release.json"
    metadata_relative = metadata_path(metadata.platform, metadata.file_list_no)
    if metadata_relative.rsplit("/", 1)[1] != metadata_file.name:
        raise ValueError("发布元数据布局不一致")

    entry_relative = entry_path(metadata.platform)
    platform_directory = platform_directory_name(metadata.platform)
    entry_base_url = f"/hotupdate/{platform_directory}"
    version_entry = build_version_entry(
        entry_relative,
        entry_base_url,
        metadata.file_list_no,
    )
    state_relative = f"{platform_directory}/server_file_list.txt"
    state_manifest_path = request.state_root / state_relative
    entry_file_path = request.cdn_root / entry_relative
    entry_written = False
    try:
        _atomic_write(metadata_file, metadata.to_json_bytes())
        _atomic_write(entry_file_path, version_entry.content)
        entry_written = True
        _atomic_write(state_manifest_path, snapshot.manifest.to_bytes())
    except Exception:
        if not entry_written and snapshot.version_dir.exists():
            shutil.rmtree(snapshot.version_dir)
        raise

    result = OfflinePublishResult(
        snapshot=snapshot,
        metadata=metadata,
        changes=changes,
        entry_path=entry_file_path,
        state_manifest_path=state_manifest_path,
    )
    return result
