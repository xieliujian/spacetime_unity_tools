"""把完整资源快照发布到 CDN 与比较状态 Git 仓库。

本模块负责组合固定 BuildRes 提交、CDN 活动清单读取、完整版本快照生成、两个仓库
提交推送和远端回读。Git 命令由注入的 ``GitRepositoryGateway`` 执行，领域编排不
直接启动 Git、GitHub 或 Jenkins 客户端。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import zipfile
import zlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast
from uuid import uuid4

from compatibility.file_list_dto import FileListRow
from core.errors import CompatibilityError, PublishError
from core.platforms import BuildPlatform
from ports.git_repository import (
    GitBranchRef,
    GitCheckout,
    GitCommitRef,
    GitRepositoryGateway,
)
from resource_hotupdate.layout import (
    entry_path,
    manifest_path,
    object_url,
    platform_directory_name,
    version_directory_path,
)
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.publisher import (
    FileChangeSet,
    OfflinePublishRequest,
    compare_file_lists,
    publish_offline,
)
from resource_hotupdate.release_metadata import ReleaseMetadata, ReleaseTriggerMode

_ALLOWED_PLATFORMS = (BuildPlatform.ANDROID, BuildPlatform.IOS, BuildPlatform.WEBGL)
_INT32_MAX = 2**31 - 1
_GIT_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_VERSION_DIRECTORY_PATTERN = re.compile(r"^version_([1-9][0-9]*)$")
_ENTRY_KEYS = frozenset({"encoding", "file_list_base_url", "file_list_no", "schema_version"})
_MAX_MANIFEST_BYTES = 64 * 1024 * 1024
_COPY_BUFFER_SIZE = 1024 * 1024
_PLATFORM_LABELS = {
    BuildPlatform.ANDROID: "Android",
    BuildPlatform.IOS: "iOS",
    BuildPlatform.WEBGL: "微信小游戏",
}


@dataclass(frozen=True, slots=True)
class GitPublishRequest:
    """一次 Git 资源热更发布的固定输入。

    字段：
        platform: Android 或 iOS。
        buildres: 只读 BuildRes 仓库及本次固定提交。
        cdn: 客户端可下载的 CDN 仓库分支。
        state: 派生比较状态仓库分支。
        workspace_root: 放置两个隔离克隆的绝对根目录。
        trigger_mode: 自动或手动上传来源模式。
        source_job: 自动上传的来源 Jenkins 任务名，手动模式可为 ``None``。
        source_build_no: 自动上传的来源构建号，手动模式可为 ``None``。
        upload_job: 当前 Upload 任务名。
        upload_build_no: 当前 Upload 构建号。
    """

    platform: BuildPlatform
    buildres: GitCommitRef
    cdn: GitBranchRef
    state: GitBranchRef
    workspace_root: Path
    trigger_mode: ReleaseTriggerMode
    source_job: str | None
    source_build_no: int | None
    upload_job: str
    upload_build_no: int

    def __post_init__(self) -> None:
        """在接触任何仓库前校验平台、引用、路径和来源字段。"""
        if self.platform not in _ALLOWED_PLATFORMS:
            raise ValueError("资源发布只支持 Android、iOS、WebGL")
        if not isinstance(self.buildres, GitCommitRef):
            raise TypeError("buildres 必须是 GitCommitRef")
        if not isinstance(self.cdn, GitBranchRef) or not isinstance(self.state, GitBranchRef):
            raise TypeError("cdn 与 state 必须是 GitBranchRef")
        if self.cdn == self.state:
            raise ValueError("CDN 与发布状态不得指向同一个仓库分支")
        if not isinstance(self.workspace_root, Path) or not self.workspace_root.is_absolute():
            raise ValueError("workspace_root 必须是绝对 Path")
        # 用固定占位版本复用来源元数据校验，确保来源缺项在克隆前失败。
        ReleaseMetadata(
            platform=self.platform,
            file_list_no=1,
            trigger_mode=self.trigger_mode,
            source_job=self.source_job,
            source_build_no=self.source_build_no,
            buildres_commit=self.buildres.commit,
            upload_job=self.upload_job,
            upload_build_no=self.upload_build_no,
        )


@dataclass(frozen=True, slots=True)
class GitPublishResult:
    """两个远端仓库发布完成或部分完成后的可审计结果。

    ``reused_existing`` 为 ``True`` 时表示命中同一 Upload 的既有版本，未创建新版本；
    此时 ``cdn_commit`` 与 ``state_commit`` 是回读确认的仓库当前提交。
    ``state_published`` 为 ``False`` 时，``state_candidate_commit`` 只记录临时克隆中
    尚未得到远端回读确认的本地候选提交，``state_commit`` 必须为空，调用方不得把
    部分结果报告为整体发布成功。
    """

    metadata: ReleaseMetadata
    changes: FileChangeSet
    manifest: HotUpdateFileList
    cdn_base_commit: str
    state_base_commit: str
    cdn_commit: str
    state_commit: str | None
    state_published: bool
    state_candidate_commit: str | None = None
    reused_existing: bool = False

    def __post_init__(self) -> None:
        """校验结果中的不可变身份和发布完成标记。"""
        if not isinstance(self.metadata, ReleaseMetadata):
            raise TypeError("metadata 必须是 ReleaseMetadata")
        if not isinstance(self.changes, FileChangeSet):
            raise TypeError("changes 必须是 FileChangeSet")
        if not isinstance(self.manifest, HotUpdateFileList):
            raise TypeError("manifest 必须是 HotUpdateFileList")
        if self.manifest.file_list_no != self.metadata.file_list_no:
            raise ValueError("manifest 与 metadata 的 FileListNo 不一致")
        commits = (self.cdn_base_commit, self.state_base_commit, self.cdn_commit)
        if any(_GIT_COMMIT_PATTERN.fullmatch(commit) is None for commit in commits):
            raise ValueError("Git 提交身份必须是完整小写 SHA")
        if self.state_commit is not None and _GIT_COMMIT_PATTERN.fullmatch(self.state_commit) is None:
            raise ValueError("state_commit 必须是完整小写 SHA")
        if (
            self.state_candidate_commit is not None
            and _GIT_COMMIT_PATTERN.fullmatch(self.state_candidate_commit) is None
        ):
            raise ValueError("state_candidate_commit 必须是完整小写 SHA")
        if self.state_published and self.state_commit is None:
            raise ValueError("已发布状态必须存在 state_commit")
        if not self.state_published and self.state_commit is not None:
            raise ValueError("未完成发布状态同步时不得声明已确认 state_commit")
        if not isinstance(self.reused_existing, bool):
            raise TypeError("reused_existing 必须是 bool")


class GitPublishIncompleteError(PublishError):
    """CDN 已推送但发布状态尚未同步并回读确认时抛出的异常。"""

    def __init__(self, result: GitPublishResult, detail: str) -> None:
        """保存部分完成结果与稳定失败说明。

        参数：
            result: 至少包含已推送 CDN 提交的结果。
            detail: 不包含凭据的失败说明。

        返回：
            无。

        异常：
            ``result`` 类型非法时抛出 ``TypeError``。

        约束与副作用：
            仅构造异常和结果引用，不执行清理或网络操作。
        """
        if not isinstance(result, GitPublishResult):
            raise TypeError("result 必须是 GitPublishResult")
        self.result = result
        self.detail = detail
        message = (
            f"CDN 提交 {result.cdn_commit} 已推送，但发布状态同步未完成: {detail}"
        )
        super().__init__(message)


def build_release_commit_message(metadata: ReleaseMetadata) -> str:
    """生成两个发布仓库共用的中文提交标题和来源正文。

    参数：
        metadata: 本次版本的结构化来源记录。

    返回：
        以固定标题开头、正文包含全部来源字段的提交消息。

    异常：
        非 ``ReleaseMetadata`` 时抛出 ``TypeError``。

    约束与副作用：
        纯内存格式化，不包含 ``BUILD_DEC`` 或任何凭据。
    """
    if not isinstance(metadata, ReleaseMetadata):
        raise TypeError("metadata 必须是 ReleaseMetadata")
    platform_label = _PLATFORM_LABELS[metadata.platform]
    source_job = metadata.source_job if metadata.source_job is not None else "无（手动上传）"
    source_build_no = (
        str(metadata.source_build_no) if metadata.source_build_no is not None else "无"
    )
    lines = (
        f"[热更] 发布 {platform_label} 资源 {metadata.version_dir}",
        "",
        f"平台：{metadata.platform.value}",
        f"文件列表版本：{metadata.file_list_no}",
        f"触发方式：{metadata.trigger_mode.value}",
        f"来源任务：{source_job}",
        f"来源构建：{source_build_no}",
        f"BuildRes 提交：{metadata.buildres_commit}",
        f"Upload 任务：{metadata.upload_job}",
        f"Upload 构建：{metadata.upload_build_no}",
    )
    return "\n".join(lines)


def _validate_safe_repository_path(repository_root: Path, relative_path: str) -> Path:
    """验证仓库相对目标及其既有父级均未通过符号链接逃逸。

    参数：
        repository_root: 隔离克隆的绝对根目录。
        relative_path: 由布局函数生成的 POSIX 相对路径。

    返回：
        目标绝对路径；末尾可以尚不存在。

    异常：
        路径非法、既有路径为符号链接或中间父级不是目录时抛出 ``PublishError``。

    约束与副作用：
        只检查路径元数据，不创建目录或文件。
    """
    if not isinstance(repository_root, Path) or not repository_root.is_absolute():
        raise PublishError("仓库根必须是绝对 Path")
    if repository_root.is_symlink() or not repository_root.is_dir():
        raise PublishError("仓库根不是已检出的普通目录")
    if relative_path.startswith("/") or "\\" in relative_path:
        raise PublishError(f"仓库目标必须是相对 POSIX 路径: {relative_path!r}")
    segments = relative_path.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        raise PublishError(f"仓库目标包含非法路径段: {relative_path!r}")
    current = repository_root
    for index, segment in enumerate(segments):
        current = current / segment
        if current.is_symlink():
            raise PublishError(f"仓库目标路径不允许符号链接: {relative_path}")
        if current.exists():
            is_final = index == len(segments) - 1
            if not is_final and not current.is_dir():
                raise PublishError(f"仓库目标父级不是目录: {relative_path}")
        else:
            # 目标或其父级不存在时，后续组件不可能形成已存在路径。
            break
    return repository_root / Path(*segments)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """在仓库工作副本内通过同目录临时文件原子写入目标。

    参数：
        path: 已通过路径安全检查的绝对目标文件。
        data: 待写入的完整 bytes。

    返回：
        无。

    异常：
        创建目录、写入或替换失败时由标准库抛出 ``OSError``。

    约束与副作用：
        成功时只保留目标；失败时清理本次随机临时文件并保留旧目标。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{uuid4().hex}")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """把 JSON 对象键值对转换为拒绝重复键的严格字典。

    参数：
        pairs: ``json.loads`` 按原始顺序提供的键值对。

    返回：
        不含重复键的普通字典。

    异常：
        同一对象出现重复键时抛出 ``ValueError``。

    约束与副作用：
        纯内存转换，不应用“后写覆盖前写”的宽松语义。
    """
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 对象存在重复字段: {key}")
        result[key] = value
    return result


def _read_entry_file(path: Path, platform: BuildPlatform) -> int:
    """严格解析 CDN 当前平台入口并返回 FileListNo。

    参数：
        path: ``versions/{platform}/entry.json`` 绝对路径。
        platform: 当前发布平台。

    返回：
        入口指定的正 Int32 版本号。

    异常：
        文件读取、JSON、字段、地址或版本号非法时抛出 ``PublishError``。

    约束与副作用：
        只读入口文件；不修改 CDN 工作副本。
    """
    try:
        raw_object: object = json.loads(
            path.read_text("utf-8"),
            object_pairs_hook=_unique_json_object,
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise PublishError("CDN 入口 JSON 读取或解析失败") from exc
    if not isinstance(raw_object, dict):
        raise PublishError("CDN 入口顶层必须是对象")
    raw = cast(dict[str, object], raw_object)
    if frozenset(raw) != _ENTRY_KEYS:
        raise PublishError("CDN 入口字段集合不符合当前协议")
    encoding = raw["encoding"]
    schema_version = raw["schema_version"]
    base_url = raw["file_list_base_url"]
    file_list_no_value = raw["file_list_no"]
    expected_base_url = f"/hotupdate/{platform_directory_name(platform)}"
    has_valid_encoding = isinstance(encoding, str) and encoding == "utf-8"
    has_valid_schema = (
        isinstance(schema_version, int)
        and not isinstance(schema_version, bool)
        and schema_version == 1
    )
    if not has_valid_encoding or not has_valid_schema:
        raise PublishError("CDN 入口 encoding 或 schema_version 不受支持")
    if base_url != expected_base_url:
        raise PublishError("CDN 入口 file_list_base_url 与平台不匹配")
    if (
        not isinstance(file_list_no_value, int)
        or isinstance(file_list_no_value, bool)
        or file_list_no_value <= 0
        or file_list_no_value > _INT32_MAX
    ):
        raise PublishError("CDN 入口 file_list_no 必须是正 Int32")
    return file_list_no_value


def _read_manifest_zip(path: Path, file_list_no: int) -> HotUpdateFileList:
    """读取单成员清单 zip 并严格恢复当前协议。

    参数：
        path: 版本目录中的 ``file_list.txt.zip``。
        file_list_no: 入口指定的期望版本号。

    返回：
        严格校验后的完整清单。

    异常：
        zip 结构、大小或清单内容非法时抛出 ``PublishError``。

    约束与副作用：
        只读压缩对象；拒绝多成员、目录成员和超大清单。
    """
    try:
        with zipfile.ZipFile(path, mode="r") as archive:
            members = archive.infolist()
            if len(members) != 1 or members[0].filename != "file_list.txt":
                raise PublishError("清单 zip 必须且只能包含 file_list.txt")
            member = members[0]
            if member.is_dir() or member.file_size > _MAX_MANIFEST_BYTES:
                raise PublishError("清单 zip 成员类型或解压大小非法")
            manifest_bytes = archive.read(member)
    except PublishError:
        raise
    except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as exc:
        raise PublishError("清单 zip 读取失败") from exc
    try:
        manifest = HotUpdateFileList.parse(
            manifest_bytes,
            expected_list_version=file_list_no,
        )
    except (CompatibilityError, UnicodeDecodeError) as exc:
        raise PublishError("完整清单协议校验失败") from exc
    return manifest


def _md5_regular_file(path: Path) -> str:
    """流式计算普通文件 MD5。

    参数：
        path: 待读取的普通文件。

    返回：
        小写十六进制 MD5。

    异常：
        读取失败时由标准库抛出 ``OSError``。

    约束与副作用：
        只读文件并使用固定缓冲区。
    """
    digest = hashlib.md5()
    with path.open("rb") as stream:
        while True:
            block = stream.read(_COPY_BUFFER_SIZE)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _md5_zip_member(path: Path, expected_member: str) -> str:
    """流式解压单成员 zip 并计算原始内容 MD5。

    参数：
        path: 传输 zip 路径。
        expected_member: 协议声明的唯一原始逻辑路径。

    返回：
        解压后原始内容的小写 MD5。

    异常：
        zip 成员不符合声明或读取失败时抛出 ``PublishError``。

    约束与副作用：
        流式读取成员，不把完整资源加载到内存。
    """
    digest = hashlib.md5()
    try:
        with zipfile.ZipFile(path, mode="r") as archive:
            members = archive.infolist()
            if len(members) != 1 or members[0].filename != expected_member:
                raise PublishError(f"资源 zip 成员与 FileName 不一致: {expected_member}")
            if members[0].is_dir():
                raise PublishError(f"资源 zip 不得包含目录成员: {expected_member}")
            with archive.open(members[0], mode="r") as stream:
                while True:
                    block = stream.read(_COPY_BUFFER_SIZE)
                    if not block:
                        break
                    digest.update(block)
    except PublishError:
        raise
    except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as exc:
        raise PublishError(f"资源 zip 读取失败: {expected_member}") from exc
    return digest.hexdigest()


def _validate_manifest_row(
    cdn_root: Path,
    platform: BuildPlatform,
    row: FileListRow,
) -> str:
    """校验一条清单记录对应对象的路径、传输大小和原始 MD5。

    参数：
        cdn_root: CDN 工作副本根目录。
        platform: 当前发布平台。
        row: 已通过当前热更协议校验的清单行。

    返回：
        该记录在其对象版本目录内的传输相对路径。

    异常：
        URL 映射、对象状态、大小或 MD5 不一致时抛出 ``PublishError``。

    约束与副作用：
        读取该行 FileVersion 对应版本目录中的对象，不修改内容。
    """
    raw_url = object_url(platform, row.file_version, row.file_name)
    compressed_path = f"{row.file_name}.zip"
    compressed_url = object_url(platform, row.file_version, compressed_path)
    compressed: bool
    transfer_path: str
    if row.file_url == raw_url:
        compressed = False
        transfer_path = row.file_name
    elif row.file_url == compressed_url:
        compressed = True
        transfer_path = compressed_path
    else:
        raise PublishError(f"清单对象 URL 无法映射到行版本: {row.file_name}")
    relative_object = f"{version_directory_path(platform, row.file_version)}/{transfer_path}"
    object_path = _validate_safe_repository_path(cdn_root, relative_object)
    if object_path.is_symlink() or not object_path.is_file():
        raise PublishError(
            f"清单对象不存在或不是普通文件: version_{row.file_version}/{transfer_path}"
        )
    actual_size = object_path.stat().st_size
    if actual_size != row.file_size:
        raise PublishError(
            f"清单对象大小不一致: {row.file_name}, 期望 {row.file_size}, 实际 {actual_size}"
        )
    actual_md5 = (
        _md5_zip_member(object_path, row.file_name)
        if compressed
        else _md5_regular_file(object_path)
    )
    if actual_md5 != row.file_md5:
        raise PublishError(f"清单对象 MD5 不一致: {row.file_name}")
    return transfer_path


def _validate_version_directory(
    version_dir: Path,
    platform: BuildPlatform,
    manifest: HotUpdateFileList,
) -> ReleaseMetadata:
    """验证增量版本目录并校验完整清单引用的全部历史对象。

    参数：
        version_dir: 待校验版本目录。
        platform: 期望平台。
        manifest: 已严格解析且可混合历史对象的完整清单。

    返回：
        已校验并属于当前平台与版本的来源元数据。

    异常：
        当前目录对象集合、历史对象、元数据、大小或内容不一致时抛出 ``PublishError``。

    约束与副作用：
        当前版本目录只能包含本版新增或变化对象；历史行从对应历史目录校验。
        拒绝符号链接、缺失对象和当前目录未登记对象。
    """
    if version_dir.is_symlink() or not version_dir.is_dir():
        raise PublishError(f"版本目录不存在或不是普通目录: {version_dir.name}")
    cdn_root = version_dir.parent.parent
    expected_paths = {"file_list.txt.zip", "release.json"}
    seen_object_locations: set[tuple[int, str]] = set()
    for row in manifest.rows:
        transfer_path = _validate_manifest_row(cdn_root, platform, row)
        location = (row.file_version, transfer_path)
        if location in seen_object_locations:
            raise PublishError(
                f"清单多条记录指向同一对象: version_{row.file_version}/{transfer_path}"
            )
        seen_object_locations.add(location)
        if row.file_version == manifest.file_list_no:
            expected_paths.add(transfer_path)

    actual_paths: set[str] = set()
    for root, directory_names, file_names in os.walk(version_dir):
        root_path = Path(root)
        for directory_name in directory_names:
            directory_path = root_path / directory_name
            if directory_path.is_symlink():
                raise PublishError("版本目录不允许符号链接目录")
        for file_name in file_names:
            file_path = root_path / file_name
            if file_path.is_symlink() or not file_path.is_file():
                raise PublishError("版本目录只允许普通文件")
            actual_paths.add(file_path.relative_to(version_dir).as_posix())
    if actual_paths != expected_paths:
        missing = sorted(expected_paths - actual_paths)
        extra = sorted(actual_paths - expected_paths)
        raise PublishError(f"版本目录与清单不一致，缺失={missing}，多余={extra}")

    release_path = version_dir / "release.json"
    try:
        metadata = ReleaseMetadata.from_json_bytes(release_path.read_bytes())
    except (OSError, ValueError) as exc:
        raise PublishError("版本来源元数据读取或解析失败") from exc
    if metadata.platform != platform or metadata.file_list_no != manifest.file_list_no:
        raise PublishError("版本来源元数据与平台或清单版本不一致")
    return metadata


@dataclass(frozen=True, slots=True)
class _ActiveVersion:
    """从 CDN 活动入口完整校验得到的当前版本身份。"""

    file_list_no: int
    manifest: HotUpdateFileList
    metadata: ReleaseMetadata


def _existing_version_numbers(cdn_root: Path, platform: BuildPlatform) -> tuple[int, ...]:
    """列出平台目录内全部合法 ``version_N`` 目录号。

    参数：
        cdn_root: CDN 工作副本根目录。
        platform: Android 或 iOS。

    返回：
        严格校验后的现有版本号元组；目录不存在时为空。

    异常：
        平台目录逃逸、版本目录名非法或版本号越界时抛出 ``PublishError``。

    约束与副作用：
        只读平台目录条目，不读取版本对象内容。
    """
    platform_directory = platform_directory_name(platform)
    platform_root = _validate_safe_repository_path(cdn_root, platform_directory)
    if not platform_root.exists():
        return ()
    if not platform_root.is_dir():
        raise PublishError(f"CDN 平台路径不是目录: {platform_directory}")
    versions: list[int] = []
    for child in platform_root.iterdir():
        if not child.name.startswith("version_"):
            continue
        match = _VERSION_DIRECTORY_PATTERN.fullmatch(child.name)
        if match is None or not child.is_dir() or child.is_symlink():
            raise PublishError(f"CDN 版本目录名或类型非法: {child.name}")
        version = int(match.group(1))
        if version > _INT32_MAX:
            raise PublishError(f"CDN 版本号超出 Int32: {child.name}")
        versions.append(version)
    versions.sort()
    return tuple(versions)


def _read_release_manifest(
    cdn_root: Path,
    platform: BuildPlatform,
    file_list_no: int,
) -> HotUpdateFileList:
    """读取并完整校验一个平台版本目录对应的清单。

    参数：
        cdn_root: CDN 工作副本根目录。
        platform: Android 或 iOS。
        file_list_no: 待读取版本号。

    返回：
        严格恢复且通过对象校验的完整清单。

    异常：
        清单缺失、协议错误或版本对象不一致时抛出 ``PublishError``。

    约束与副作用：
        只读一个版本目录和清单 zip。
    """
    relative_manifest = manifest_path(platform, file_list_no)
    active_manifest_path = _validate_safe_repository_path(cdn_root, relative_manifest)
    if not active_manifest_path.exists() or not active_manifest_path.is_file():
        raise PublishError(f"CDN 版本清单不存在或不是普通文件: version_{file_list_no}")
    manifest = _read_manifest_zip(active_manifest_path, file_list_no)
    version_dir = _validate_safe_repository_path(
        cdn_root,
        version_directory_path(platform, file_list_no),
    )
    _validate_version_directory(version_dir, platform, manifest)
    return manifest


def _read_release_metadata_only(
    cdn_root: Path,
    platform: BuildPlatform,
    file_list_no: int,
) -> ReleaseMetadata:
    """读取单个历史版本来源元数据，用于识别重复 Upload。

    参数：
        cdn_root: CDN 工作副本根目录。
        platform: Android 或 iOS。
        file_list_no: 待检查版本号。

    返回：
        通过严格解码并匹配平台与版本的来源元数据。

    异常：
        元数据缺失、JSON 非法或身份不匹配时抛出 ``PublishError``。

    约束与副作用：
        只读 ``release.json``，对象与清单完整性在确认身份匹配后另行校验。
    """
    relative_metadata = f"{version_directory_path(platform, file_list_no)}/release.json"
    metadata_path_obj = _validate_safe_repository_path(cdn_root, relative_metadata)
    if not metadata_path_obj.exists() or not metadata_path_obj.is_file():
        raise PublishError(f"CDN 历史版本缺少来源元数据: version_{file_list_no}")
    try:
        metadata = ReleaseMetadata.from_json_bytes(metadata_path_obj.read_bytes())
    except (OSError, ValueError) as exc:
        raise PublishError(f"CDN 历史版本来源元数据非法: version_{file_list_no}") from exc
    if metadata.platform != platform or metadata.file_list_no != file_list_no:
        raise PublishError(f"CDN 历史版本来源元数据与目录不一致: version_{file_list_no}")
    return metadata


def _read_active_version(
    cdn_root: Path,
    platform: BuildPlatform,
) -> _ActiveVersion | None:
    """读取 CDN 仓库当前活动入口，并从活动清单修复比较基线。

    参数：
        cdn_root: 已检出的 CDN 仓库根目录。
        platform: 当前发布平台。

    返回：
        首次发布返回 ``None``；已有活动版本时返回已校验的身份、清单和元数据。

    异常：
        入口存在但清单、对象或元数据损坏时抛出 ``PublishError``。

    约束与副作用：
        只读 CDN 工作副本；不读取派生发布状态作为权威基线。
    """
    active_entry_path = _validate_safe_repository_path(cdn_root, entry_path(platform))
    if not active_entry_path.exists():
        return None
    if not active_entry_path.is_file():
        raise PublishError("CDN 入口不是普通文件")
    file_list_no = _read_entry_file(active_entry_path, platform)
    version_dir = _validate_safe_repository_path(
        cdn_root,
        version_directory_path(platform, file_list_no),
    )
    if not version_dir.exists() or not version_dir.is_dir():
        raise PublishError("CDN 活动入口指向的版本目录不存在")
    relative_manifest = manifest_path(platform, file_list_no)
    active_manifest_path = _validate_safe_repository_path(cdn_root, relative_manifest)
    if not active_manifest_path.exists() or not active_manifest_path.is_file():
        raise PublishError("CDN 活动入口指向的清单 zip 不存在")
    manifest = _read_manifest_zip(active_manifest_path, file_list_no)
    metadata = _validate_version_directory(version_dir, platform, manifest)
    return _ActiveVersion(file_list_no, manifest, metadata)


def _read_previous_manifest(
    cdn_root: Path,
    platform: BuildPlatform,
    before_file_list_no: int,
) -> HotUpdateFileList | None:
    """读取活动版本之前最近保留版本的完整清单，用于重试时重建变化摘要。

    参数：
        cdn_root: CDN 工作副本根目录。
        platform: Android 或 iOS。
        before_file_list_no: 当前活动版本号，只寻找更小版本。

    返回：
        最近旧版本清单；首次发布没有旧版本时返回 ``None``。

    异常：
        最近旧版本损坏时抛出 ``PublishError``，不得用猜测的基线生成报告。

    约束与副作用：
        只读一个最近旧版本目录；不修改当前活动版本。
    """
    previous_numbers = tuple(
        number
        for number in _existing_version_numbers(cdn_root, platform)
        if number < before_file_list_no
    )
    if not previous_numbers:
        return None
    previous_number = previous_numbers[-1]
    previous_manifest = _read_release_manifest(cdn_root, platform, previous_number)
    return previous_manifest


def _allocate_file_list_no(
    cdn_root: Path,
    platform: BuildPlatform,
    active_file_list_no: int | None,
) -> int:
    """根据入口和已有版本目录分配严格递增的新版本号。

    参数：
        cdn_root: 已检出的 CDN 仓库根目录。
        platform: 当前发布平台。
        active_file_list_no: 活动入口版本；首次发布为 ``None``。

    返回：
        大于全部已有版本目录和活动入口的正 Int32 版本号。

    异常：
        已有版本目录名非法或版本耗尽时抛出 ``PublishError``。

    约束与副作用：
        只读平台目录；不覆盖未引用目录或被占用版本。
    """
    existing_numbers = list(_existing_version_numbers(cdn_root, platform))
    if active_file_list_no is not None:
        existing_numbers.append(active_file_list_no)
    next_version = max(existing_numbers, default=0) + 1
    if next_version > _INT32_MAX:
        raise PublishError("CDN 资源版本号已耗尽")
    return next_version


def _verify_remote_head(gateway: GitRepositoryGateway, reference: GitBranchRef, commit: str) -> None:
    """回读远端分支并与刚推送提交精确比较。

    参数：
        gateway: Git 仓库适配器。
        reference: 刚推送的远端分支。
        commit: 期望远端当前完整提交。

    返回：
        无。

    异常：
        远端读取失败或提交不一致时抛出 ``PublishError``。

    约束与副作用：
        只读访问远端，不推进或覆盖任何引用。
    """
    remote_commit = gateway.remote_head(reference)
    if remote_commit != commit:
        raise PublishError(
            f"Git 推送后回读不一致: 期望 {commit}, 实际 {remote_commit}"
        )


def _sync_state_manifest(
    gateway: GitRepositoryGateway,
    state_checkout: GitCheckout,
    metadata: ReleaseMetadata,
    manifest: HotUpdateFileList,
    pending_result: GitPublishResult,
    *,
    force_commit: bool,
) -> GitPublishResult:
    """把活动完整清单原子同步到发布状态分支并回读确认。

    参数：
        gateway: Git 仓库适配器。
        state_checkout: 已检出的发布状态分支工作副本。
        metadata: 当前发布来源记录。
        manifest: CDN 已经生效的完整清单。
        pending_result: 已确认 CDN 提交后的部分结果。
        force_commit: 常规新发布为 ``True``；幂等重试仅在状态不一致时提交。

    返回：
        发布状态已推送并回读确认的完整结果。

    异常：
        路径、写入、提交、推送或回读失败时抛出携带部分结果的
        ``GitPublishIncompleteError``。

    约束与副作用：
        只修改状态仓库 ``{platform}/server_file_list.txt``；远端冲突时普通推送失败，
        不覆盖其他平台或并发提交。
    """
    state_relative_path = f"{platform_directory_name(metadata.platform)}/server_file_list.txt"
    expected_bytes = manifest.to_bytes()
    current_pending = pending_result
    try:
        state_reference = state_checkout.reference
        if not isinstance(state_reference, GitBranchRef):
            raise PublishError("发布状态工作副本必须绑定可写分支")
        target_path = _validate_safe_repository_path(
            state_checkout.root,
            state_relative_path,
        )
        if force_commit:
            if not target_path.is_file():
                raise PublishError("新发布未生成预期的发布状态清单")
            actual_bytes = target_path.read_bytes()
            if actual_bytes != expected_bytes:
                raise PublishError("新发布生成的发布状态清单与完整清单不一致")
            needs_commit = True
        else:
            if target_path.exists() and not target_path.is_file():
                raise PublishError("发布状态清单路径不是普通文件")
            existing_bytes = target_path.read_bytes() if target_path.is_file() else None
            needs_commit = existing_bytes != expected_bytes
            if needs_commit:
                _atomic_write_bytes(target_path, expected_bytes)

        if needs_commit:
            local_commit = gateway.commit_paths(
                state_checkout,
                (state_relative_path,),
                build_release_commit_message(metadata),
            )
            if local_commit is None:
                # 无变化发布只新增 CDN 清单目录，比较状态清单字节保持不变。
                verified_commit = state_checkout.commit
            else:
                current_pending = replace(
                    current_pending,
                    state_candidate_commit=local_commit,
                )
                pushed_commit = gateway.push(state_checkout, state_reference)
                if pushed_commit != local_commit:
                    raise PublishError("Git 状态推送返回提交与本地提交不一致")
                verified_commit = pushed_commit
        else:
            verified_commit = state_checkout.commit
        _verify_remote_head(gateway, state_reference, verified_commit)
    except Exception as exc:
        raise GitPublishIncompleteError(current_pending, str(exc)) from exc
    completed_result = replace(
        current_pending,
        state_commit=verified_commit,
        state_published=True,
    )
    return completed_result


def _matches_request_identity(
    metadata: ReleaseMetadata,
    request: GitPublishRequest,
) -> bool:
    """判断已发布来源元数据是否属于当前同一次 Upload。

    参数：
        metadata: 某个 CDN 版本保存的来源记录。
        request: 当前发布请求。

    返回：
        平台、触发模式、BuildRes 提交及 Source/Upload 身份全部相同时为 ``True``。

    异常：
        无。

    约束与副作用：
        纯内存逐字段比较，不把版本号作为输入身份。
    """
    is_matching = (
        metadata.platform == request.platform
        and metadata.trigger_mode == request.trigger_mode
        and metadata.source_job == request.source_job
        and metadata.source_build_no == request.source_build_no
        and metadata.buildres_commit == request.buildres.commit
        and metadata.upload_job == request.upload_job
        and metadata.upload_build_no == request.upload_build_no
    )
    return is_matching


def _find_matching_upload_version(
    request: GitPublishRequest,
    cdn_root: Path,
    active_version: _ActiveVersion | None,
) -> _ActiveVersion | None:
    """扫描当前与历史版本，定位来源身份完全一致的既有 Upload。

    参数：
        request: 当前发布请求。
        cdn_root: CDN 工作副本根目录。
        active_version: 已校验的当前活动版本，可为空。

    返回：
        唯一匹配的已校验版本；没有任何匹配时返回 ``None``。

    异常：
        历史元数据损坏、匹配版本快照损坏或同一 Upload 出现多个版本时抛出
        ``PublishError``。

    约束与副作用：
        除读取历史元数据外不修改仓库；命中历史版本时完整校验其清单和对象。
    """
    matching_numbers: list[int] = []
    existing_numbers = _existing_version_numbers(cdn_root, request.platform)
    for file_list_no in existing_numbers:
        if active_version is not None and file_list_no == active_version.file_list_no:
            metadata = active_version.metadata
        else:
            metadata = _read_release_metadata_only(
                cdn_root,
                request.platform,
                file_list_no,
            )
        if _matches_request_identity(metadata, request):
            matching_numbers.append(file_list_no)
    if not matching_numbers:
        return None
    if len(matching_numbers) != 1:
        raise PublishError(
            f"同一 Upload 身份对应多个 CDN 版本: {matching_numbers}"
        )
    matched_number = matching_numbers[0]
    if active_version is not None and matched_number == active_version.file_list_no:
        return active_version
    matched_manifest = _read_release_manifest(
        cdn_root,
        request.platform,
        matched_number,
    )
    matched_metadata = _read_release_metadata_only(
        cdn_root,
        request.platform,
        matched_number,
    )
    return _ActiveVersion(matched_number, matched_manifest, matched_metadata)


def _resume_matching_upload(
    request: GitPublishRequest,
    gateway: GitRepositoryGateway,
    cdn_checkout: GitCheckout,
    state_checkout: GitCheckout,
    matched_version: _ActiveVersion,
    *,
    is_active_version: bool,
) -> GitPublishResult:
    """返回已有 Upload 的幂等结果，并仅在活动版本时修复派生状态。

    参数：
        request: 本次请求，含 Upload 任务与构建号。
        gateway: Git 仓库适配器。
        cdn_checkout: CDN 分支工作副本。
        state_checkout: 发布状态分支工作副本。
        matched_version: 来源身份与本次请求一致的已校验历史或活动版本。
        is_active_version: 匹配版本是否仍是 CDN 当前入口版本。

    返回：
        不创建新版本的幂等完成结果。

    异常：
        CDN 或状态远端在准备期间前进、旧快照损坏或活动状态修复失败时抛出异常。

    约束与副作用：
        匹配时绝不创建新 CDN 版本或回退入口。只有匹配版本仍是活动版本时，才修复
        状态仓库中的活动清单；历史重放保持当前入口和状态不变。
    """
    previous_manifest = _read_previous_manifest(
        cdn_checkout.root,
        request.platform,
        matched_version.file_list_no,
    )
    changes = compare_file_lists(previous_manifest, matched_version.manifest)
    pending_result = GitPublishResult(
        metadata=matched_version.metadata,
        changes=changes,
        manifest=matched_version.manifest,
        cdn_base_commit=cdn_checkout.commit,
        state_base_commit=state_checkout.commit,
        cdn_commit=cdn_checkout.commit,
        state_commit=None,
        state_published=False,
        reused_existing=True,
    )
    try:
        _verify_remote_head(gateway, request.cdn, cdn_checkout.commit)
    except Exception as exc:
        raise PublishError(f"幂等重试时 CDN 分支已前进: {exc}") from exc
    if not is_active_version:
        try:
            _verify_remote_head(gateway, request.state, state_checkout.commit)
        except Exception as exc:
            raise PublishError(f"历史 Upload 重放时状态分支已前进: {exc}") from exc
        historical_result = replace(
            pending_result,
            state_commit=state_checkout.commit,
            state_published=True,
        )
        return historical_result
    completed_result = _sync_state_manifest(
        gateway,
        state_checkout,
        matched_version.metadata,
        matched_version.manifest,
        pending_result,
        force_commit=False,
    )
    return completed_result


def _verify_checkout_ownership(
    checkout: GitCheckout,
    expected_reference: GitBranchRef | GitCommitRef,
    expected_root: Path,
) -> GitCheckout:
    """复核适配器返回的工作副本确实属于本次请求和隔离目录。

    参数：
        checkout: Git 适配器返回的检出记录。
        expected_reference: 本次请求的分支或固定提交引用。
        expected_root: 编排层指定的唯一工作副本目标。

    返回：
        校验通过的同一 ``GitCheckout``。

    异常：
        类型、引用、分支、提交或根目录归属不一致时抛出 ``PublishError`` / ``TypeError``。

    约束与副作用：
        纯内存和路径解析校验，不接受注入适配器返回的其他仓库内容。
    """
    if not isinstance(checkout, GitCheckout):
        raise TypeError("gateway 必须返回 GitCheckout")
    if checkout.reference != expected_reference:
        raise PublishError("Git 检出引用与本次请求不一致")
    expected_branch = (
        expected_reference.branch if isinstance(expected_reference, GitBranchRef) else None
    )
    if checkout.branch != expected_branch:
        raise PublishError("Git 检出分支与本次请求不一致")
    if isinstance(expected_reference, GitCommitRef) and checkout.commit != expected_reference.commit:
        raise PublishError("BuildRes 检出提交与 RESOURCE_COMMIT 不一致")
    expected_resolved = expected_root.resolve(strict=False)
    actual_resolved = checkout.root.resolve(strict=False)
    if actual_resolved != expected_resolved:
        raise PublishError("Git 检出目录不属于本次隔离工作区")
    return checkout


def publish_git_release(
    request: GitPublishRequest,
    *,
    gateway: GitRepositoryGateway,
) -> GitPublishResult:
    """把固定 BuildRes 提交作为完整新版本发布到两个远端仓库。

    参数：
        request: 本次发布平台、三个仓库引用、临时根和来源字段。
        gateway: 隔离检出、提交、推送和远端回读端口实现。

    返回：
        只有 CDN 与发布状态均已推送并回读一致时才返回 ``state_published=True`` 结果。

    异常：
        输入、活动 CDN、对象校验、提交或 CDN 推送失败时抛出 ``PublishError``；
        CDN 推送后状态同步失败时抛出携带部分结果的 ``GitPublishIncompleteError``。

    约束与副作用：
        在 ``workspace_root`` 下创建临时克隆并访问三个配置仓库；无论成功或失败都清理
        临时目录。先推送完整 CDN 版本和入口，再提交推送派生比较状态。
    """
    if not isinstance(request, GitPublishRequest):
        raise TypeError("request 必须是 GitPublishRequest")
    request.workspace_root.mkdir(parents=True, exist_ok=True)
    prefix = f".hotupdate-{request.platform.value}-"
    with tempfile.TemporaryDirectory(dir=request.workspace_root, prefix=prefix) as temporary:
        root = Path(temporary)
        buildres_target = root / "buildres"
        cdn_target = root / "cdn"
        state_target = root / "state"
        buildres_checkout = _verify_checkout_ownership(
            gateway.materialize_commit(request.buildres, buildres_target),
            request.buildres,
            buildres_target,
        )
        cdn_checkout = _verify_checkout_ownership(
            gateway.checkout_branch(request.cdn, cdn_target),
            request.cdn,
            cdn_target,
        )
        state_checkout = _verify_checkout_ownership(
            gateway.checkout_branch(request.state, state_target),
            request.state,
            state_target,
        )
        active_version = _read_active_version(cdn_checkout.root, request.platform)
        matched_version = _find_matching_upload_version(
            request,
            cdn_checkout.root,
            active_version,
        )
        if matched_version is not None:
            is_active_version = (
                active_version is not None
                and matched_version.file_list_no == active_version.file_list_no
            )
            resumed_result = _resume_matching_upload(
                request,
                gateway,
                cdn_checkout,
                state_checkout,
                matched_version,
                is_active_version=is_active_version,
            )
            return resumed_result
        active_file_list_no = (
            active_version.file_list_no if active_version is not None else None
        )
        active_manifest = active_version.manifest if active_version is not None else None
        file_list_no = _allocate_file_list_no(
            cdn_checkout.root,
            request.platform,
            active_file_list_no,
        )
        version_relative = version_directory_path(request.platform, file_list_no)
        entry_relative = entry_path(request.platform)
        state_relative_path = f"{platform_directory_name(request.platform)}/server_file_list.txt"
        _validate_safe_repository_path(cdn_checkout.root, version_relative)
        _validate_safe_repository_path(cdn_checkout.root, entry_relative)
        _validate_safe_repository_path(state_checkout.root, state_relative_path)
        metadata = ReleaseMetadata(
            platform=request.platform,
            file_list_no=file_list_no,
            trigger_mode=request.trigger_mode,
            source_job=request.source_job,
            source_build_no=request.source_build_no,
            buildres_commit=buildres_checkout.commit,
            upload_job=request.upload_job,
            upload_build_no=request.upload_build_no,
        )
        offline_result = publish_offline(
            OfflinePublishRequest(
                metadata=metadata,
                source_dir=buildres_checkout.root,
                cdn_root=cdn_checkout.root,
                state_root=state_checkout.root,
                previous_file_list=active_manifest,
            )
        )
        written_metadata = _validate_version_directory(
            offline_result.version_dir,
            request.platform,
            offline_result.snapshot.manifest,
        )
        if written_metadata != metadata:
            raise PublishError("新快照来源元数据与本次请求不一致")
        commit_message = build_release_commit_message(metadata)
        written_cdn_commit = gateway.commit_paths(
            cdn_checkout,
            (version_relative, entry_relative),
            commit_message,
        )
        if written_cdn_commit is None:
            raise PublishError("Git CDN 发布没有任何待提交改动")
        cdn_commit = written_cdn_commit
        cdn_pushed_commit = gateway.push(cdn_checkout, request.cdn)
        if cdn_pushed_commit != cdn_commit:
            raise PublishError("Git CDN 推送返回提交与本地提交不一致")

        pending_result = GitPublishResult(
            metadata=metadata,
            changes=offline_result.changes,
            manifest=offline_result.snapshot.manifest,
            cdn_base_commit=cdn_checkout.commit,
            state_base_commit=state_checkout.commit,
            cdn_commit=cdn_commit,
            state_commit=None,
            state_published=False,
        )
        try:
            _verify_remote_head(gateway, request.cdn, cdn_commit)
        except Exception as exc:
            raise GitPublishIncompleteError(pending_result, f"CDN 回读失败: {exc}") from exc
        completed_result = _sync_state_manifest(
            gateway,
            state_checkout,
            metadata,
            offline_result.snapshot.manifest,
            pending_result,
            force_commit=True,
        )
        return completed_result
