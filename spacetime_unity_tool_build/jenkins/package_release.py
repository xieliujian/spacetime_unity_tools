"""Jenkins 平台打包入口：从当前已发布资源快照解析固定打包输入。

Jenkins 打包页面只保留构建开关。本入口读取平台配置中的 CDN 仓库、分支和客户端入口，
在一个临时浅克隆里读取 ``versions/<platform>/entry.json`` 指向的版本及其
``release.json``，再把同一条发布记录中的完整提交、版本号和入口地址显式交给原 Android
、iOS 或微信小游戏打包脚本。这里不读取 BuildRes 的最新 ``main``，也不从 Jenkins 的历史成功记录猜
资源版本，避免提交、版本和包内文件来自不同快照。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))

from platform_config import (  # noqa: E402
    github_git_config_args,
    load_platform,
    remote_url_for_host,
)
from integrations.cos import TencentCosGateway  # noqa: E402
from ports.cos_storage import CosObjectGateway  # noqa: E402
from resource_hotupdate.package_inputs import validate_entry_url  # noqa: E402
from resource_hotupdate.release_metadata import ReleaseMetadata  # noqa: E402

_ALLOWED_PLATFORMS = frozenset({"android", "ios", "webgl"})
_ENTRY_KEYS = frozenset(
    {"encoding", "file_list_base_url", "file_list_no", "schema_version"}
)
_INT32_MAX = 2**31 - 1
_GIT_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
PACKAGE_SCRIPTS = {
    "android": MODULE_DIR / "run_package_android.py",
    "ios": MODULE_DIR / "run_package_ios.py",
    "webgl": MODULE_DIR / "run_package_wechat.py",
}


def _platform_directory_name(platform_name: str) -> str:
    """返回资源入口与版本目录使用的平台目录名。"""
    if platform_name == "webgl":
        return "wechat"
    return platform_name


@dataclass(frozen=True, slots=True)
class PublishedPackageInputs:
    """一次移动端打包从同一 CDN 已发布版本解析出的固定输入。"""

    resource_commit: str
    resource_version: int
    entry_url: str
    cdn_commit: str
    fallback_entry_urls: tuple[str, ...] = ()


def _platform_entry_candidates(platform_name: str, settings: Mapping[str, str]) -> tuple[str, ...]:
    """读取本地候选并追加 COS 兜底入口，返回去重后的有序列表。"""
    directory_name = _platform_directory_name(platform_name)
    if platform_name == "webgl":
        base_value = settings.get("cos_file_list_base_url", "").strip()
        if not base_value:
            raise RuntimeError("微信打包缺少 cos_file_list_base_url")
        try:
            base = validate_entry_url(base_value).rstrip("/")
        except ValueError as error:
            raise RuntimeError(f"微信 COS 资源基础地址非法: {error}") from error
        parsed = urlsplit(base)
        if parsed.scheme.lower() != "https":
            raise RuntimeError("微信资源基础地址必须使用 HTTPS")
        path = parsed.path.rstrip("/")
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        cos_entry = f"{parsed.scheme}://{parsed.netloc}{parent}/versions/{directory_name}/entry.json"
        return (cos_entry,)

    primary = validate_entry_url(_require_text(settings, "hotupdate_entry_url"))
    configured = settings.get("hotupdate_local_entry_urls", "").strip()
    local_values = [primary]
    if configured:
        for raw_value in configured.replace("\n", ",").split(","):
            value = raw_value.strip()
            if not value:
                continue
            try:
                local_values.append(validate_entry_url(value))
            except ValueError as error:
                raise RuntimeError(f"平台配置本地热更入口非法: {error}") from error
    ordered: list[str] = []
    for value in local_values:
        if value not in ordered:
            ordered.append(value)

    base_value = settings.get("cos_file_list_base_url", "").strip()
    if base_value:
        base = validate_entry_url(base_value).rstrip("/")
        parsed = urlsplit(base)
        path = parsed.path.rstrip("/")
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        cos_entry = f"{parsed.scheme}://{parsed.netloc}{parent}/versions/{directory_name}/entry.json"
        ordered.append(cos_entry)
    return tuple(ordered)


def _cos_metadata_key(platform_name: str, version: int) -> str:
    """返回与 GitHub CDN 一致的 COS 发布来源记录键。"""
    directory_name = _platform_directory_name(platform_name)
    return f"{directory_name}/version_{version}/release.json"


def _verify_cos_matches_local(
    platform_name: str,
    version: int,
    local_metadata: ReleaseMetadata,
    settings: Mapping[str, str],
    gateway: CosObjectGateway,
) -> None:
    """确认 COS 当前入口和私有来源记录与本地 Git 已发布版本完全一致。"""
    directory_name = _platform_directory_name(platform_name)
    expected_base = validate_entry_url(_require_text(settings, "cos_file_list_base_url")).rstrip("/")
    entry_bytes = gateway.get_bytes(f"versions/{directory_name}/entry.json")
    if entry_bytes is None:
        raise RuntimeError("COS 尚未镜像当前平台入口，请先成功执行资源上传")
    try:
        raw = json.loads(entry_bytes.decode("utf-8"), object_pairs_hook=_unique_json_object)
    except (UnicodeDecodeError, ValueError) as error:
        raise RuntimeError("COS 已发布入口非法") from error
    if not isinstance(raw, dict):
        raise RuntimeError("COS 已发布入口顶层非法")
    raw_entry = cast(dict[str, object], raw)
    if raw_entry.get("file_list_no") != version or raw_entry.get("file_list_base_url") != expected_base:
        raise RuntimeError("COS 镜像版本或基础地址与本地已发布版本不一致")
    metadata_bytes = gateway.get_bytes(_cos_metadata_key(platform_name, version))
    if metadata_bytes is None:
        raise RuntimeError("COS 缺少当前版本的私有来源记录")
    try:
        cos_metadata = ReleaseMetadata.from_json_bytes(metadata_bytes)
    except ValueError as error:
        raise RuntimeError("COS 私有来源记录非法") from error
    if cos_metadata != local_metadata:
        raise RuntimeError("COS 镜像来源记录与本地已发布版本不一致")


def _require_text(settings: Mapping[str, str], field_name: str) -> str:
    """读取平台配置中的非空字符串字段。

    参数：
        settings: ``platforms.toml`` 的平台配置。
        field_name: 必填字段名。

    返回：
        去掉首尾空白后的字段值。

    异常：
        字段缺失、不是字符串或只有空白时抛出 ``RuntimeError``。

    约束与副作用：
        纯内存校验。
    """
    value = settings.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"平台配置缺少已发布资源字段 {field_name}")
    return value.strip()


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """把 JSON 对象转换为拒绝重复字段的字典。

    参数：
        pairs: JSON 解析器提供的原始键值对。

    返回：
        不含重复键的字典。

    异常：
        同一对象出现重复键时抛出 ``ValueError``。

    约束与副作用：
        纯内存转换，不采用后写覆盖前写的宽松语义。
    """
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 对象存在重复字段: {key}")
        result[key] = value
    return result


def _parse_active_version(data: bytes, platform_name: str) -> int:
    """严格解析 CDN 当前版本入口并返回 FileListNo。

    参数：
        data: ``versions/<platform>/entry.json`` 的 UTF-8 字节。
        platform_name: ``android``、``ios`` 或 ``webgl``。

    返回：
        入口指向的正 Int32 版本号。

    异常：
        JSON、字段集合、编码、地址或版本号不符合协议时抛出 ``ValueError``。

    约束与副作用：
        纯内存解析。
    """
    try:
        raw_object: object = json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique_json_object
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("CDN 版本入口 JSON 非法") from error
    if not isinstance(raw_object, dict):
        raise ValueError("CDN 版本入口顶层必须是对象")
    raw = cast(dict[str, object], raw_object)
    if frozenset(raw) != _ENTRY_KEYS:
        raise ValueError("CDN 版本入口字段集合不符合协议")
    version_value = raw["file_list_no"]
    is_valid_version = (
        isinstance(version_value, int)
        and not isinstance(version_value, bool)
        and 1 <= version_value <= _INT32_MAX
    )
    directory_name = _platform_directory_name(platform_name)
    if (
        raw["encoding"] != "utf-8"
        or raw["schema_version"] != 1
        or raw["file_list_base_url"] != f"/hotupdate/{directory_name}"
        or not is_valid_version
    ):
        raise ValueError("CDN 版本入口字段值不符合当前平台协议")
    return cast(int, version_value)


def _run_git(arguments: list[str]) -> bytes:
    """执行只读 Git 命令并返回标准输出字节。

    参数：
        arguments: 不含 ``git`` 可执行文件本身的参数。

    返回：
        命令成功时的原始标准输出。

    异常：
        无法启动 Git 或命令返回非零时抛出 ``RuntimeError``。

    约束与副作用：
        仅访问解析器创建的临时仓库；Git 配置沿用当前构建账号，不记录认证信息。
    """
    command = ["git", *github_git_config_args(), *arguments]
    try:
        completed = subprocess.run(
            command,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as error:
        raise RuntimeError(f"无法执行 Git: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Git 读取已发布资源失败: {detail or completed.returncode}")
    return completed.stdout


def _clone_cdn_snapshot(cdn_repo: str, branch: str, destination: Path) -> str:
    """浅克隆 CDN 仓库当前分支并返回本次固定的提交。

    参数：
        cdn_repo: 平台配置中的 CDN 仓库地址。
        branch: 热更发布分支。
        destination: 本次解析独占的临时目录。

    返回：
        克隆取得的完整 40 位 CDN 提交 SHA。

    异常：
        Git 克隆或提交解析失败时抛出 ``RuntimeError``。

    约束与副作用：
        只写临时目录；不更新 Jenkins 工作区内的资源仓库。
    """
    remote_url = remote_url_for_host(cdn_repo)
    _run_git(
        [
            "clone",
            "--quiet",
            "--depth",
            "1",
            "--no-checkout",
            "--branch",
            branch,
            "--single-branch",
            "--",
            remote_url,
            str(destination),
        ]
    )
    commit = _run_git(["-C", str(destination), "rev-parse", "HEAD"]).decode(
        "ascii", errors="strict"
    ).strip()
    if _GIT_COMMIT_PATTERN.fullmatch(commit) is None:
        raise RuntimeError("CDN 当前提交不是完整 40 位 SHA")
    return commit


def _read_snapshot_file(repository: Path, relative_path: str) -> bytes:
    """从已固定提交的临时 CDN 仓库读取一个普通文件。

    参数：
        repository: 已浅克隆的临时仓库。
        relative_path: 仓库内的 POSIX 相对路径。

    返回：
        文件原始字节。

    异常：
        文件不存在、不是普通 blob 或 Git 读取失败时抛出 ``RuntimeError``。

    约束与副作用：
        只读 ``HEAD`` 提交中的对象，不读取工作副本未跟踪文件。
    """
    try:
        return _run_git(["-C", str(repository), "show", f"HEAD:{relative_path}"])
    except RuntimeError as error:
        raise RuntimeError(f"已发布快照缺少文件 {relative_path}") from error


def _resolve_snapshot_version(
    repository: Path, platform_name: str
) -> tuple[int, ReleaseMetadata]:
    """读取入口指向的版本及其来源记录并交叉校验。

    参数：
        repository: 已固定提交的临时 CDN 仓库。
        platform_name: ``android``、``ios`` 或 ``webgl``。

    返回：
        入口版本号与同版本发布来源记录。

    异常：
        入口、来源记录非法，平台或版本不一致，或 BuildRes 提交不是 40 位 SHA 时抛出
        ``RuntimeError``。

    约束与副作用：
        只读取同一 ``HEAD`` 提交的两个协议文件，不访问资源仓库。
    """
    directory_name = _platform_directory_name(platform_name)
    try:
        entry_bytes = _read_snapshot_file(
            repository, f"versions/{directory_name}/entry.json"
        )
    except RuntimeError as error:
        raise RuntimeError(
            f"尚无已发布的 {platform_name} 资源版本，请先成功执行资源上传后再打包"
        ) from error
    try:
        version = _parse_active_version(entry_bytes, platform_name)
    except ValueError as error:
        raise RuntimeError(f"已发布 CDN 入口非法: {error}") from error

    metadata_path = f"{directory_name}/version_{version}/release.json"
    try:
        metadata_bytes = _read_snapshot_file(repository, metadata_path)
    except RuntimeError as error:
        raise RuntimeError(
            f"已发布 CDN 入口版本 {version} 没有对应版本的发布来源记录"
        ) from error
    try:
        metadata = ReleaseMetadata.from_json_bytes(metadata_bytes)
    except ValueError as error:
        raise RuntimeError(f"已发布资源来源记录非法: {error}") from error
    if (
        metadata.platform.value != platform_name
        or metadata.file_list_no != version
        or metadata.version_dir != f"version_{version}"
    ):
        raise RuntimeError("已发布资源入口与来源记录的版本或平台不一致")
    if _GIT_COMMIT_PATTERN.fullmatch(metadata.buildres_commit) is None:
        raise RuntimeError("已发布资源的 BuildRes 提交不是完整 40 位 SHA")
    return version, metadata


def resolve_published_package_inputs(
    platform_name: str,
    settings: Mapping[str, str],
    *,
    cos_gateway: CosObjectGateway | None = None,
) -> PublishedPackageInputs:
    """从平台当前已发布 CDN 快照解析移动端打包输入。

    参数：
        platform_name: ``android``、``ios`` 或 ``webgl``。
        settings: ``platforms.toml`` 中该平台的配置。

    返回：
        同一已发布版本固定的提交、版本号、客户端入口与 CDN 提交。

    异常：
        平台、配置、入口地址、CDN 内容或来源记录非法时抛出 ``RuntimeError``。

    约束与副作用：
        创建并清理临时浅克隆；不修改 BuildRes、StreamingAssets 或 Jenkins 构建参数。
    """
    normalized_platform = platform_name.strip().lower()
    if normalized_platform not in _ALLOWED_PLATFORMS:
        raise RuntimeError(f"自动解析已发布资源不支持平台: {normalized_platform}")
    cdn_repo = _require_text(settings, "cdn_repo")
    branch = _require_text(settings, "hotupdate_branch")
    entry_candidates = _platform_entry_candidates(normalized_platform, settings)
    entry_url = entry_candidates[0]

    with tempfile.TemporaryDirectory(prefix="spacetime-published-resource-") as temporary:
        repository = Path(temporary) / "cdn"
        cdn_commit = _clone_cdn_snapshot(cdn_repo, branch, repository)
        version, metadata = _resolve_snapshot_version(repository, normalized_platform)
    if settings.get("cos_file_list_base_url", "").strip():
        gateway = cos_gateway
        if gateway is None:
            bucket = _require_text(settings, "cos_bucket")
            region = _require_text(settings, "cos_region")
            gateway = TencentCosGateway.from_environment(bucket, region)
        _verify_cos_matches_local(
            normalized_platform,
            version,
            metadata,
            settings,
            gateway,
        )
    return PublishedPackageInputs(
        resource_commit=metadata.buildres_commit,
        resource_version=version,
        entry_url=entry_url,
        cdn_commit=cdn_commit,
        fallback_entry_urls=entry_candidates[1:],
    )


def build_packager_environment(
    inputs: PublishedPackageInputs, base: Mapping[str, str] | None = None
) -> dict[str, str]:
    """生成传给原打包脚本的环境，覆盖任何残留手工输入。

    参数：
        inputs: 从同一个已发布快照解析出的固定输入。
        base: 可选环境映射，缺省使用当前进程环境。

    返回：
        已写入三个资源参数的新环境字典。

    异常：
        无。

    约束与副作用：
        纯内存复制，不修改调用方的环境字典。
    """
    environment = dict(os.environ if base is None else base)
    environment["RESOURCE_COMMIT"] = inputs.resource_commit
    environment["RESOURCE_VERSION"] = str(inputs.resource_version)
    environment["HOTUPDATE_ENTRY_URL"] = inputs.entry_url
    environment["HOTUPDATE_FALLBACK_ENTRY_URLS"] = "\n".join(inputs.fallback_entry_urls)
    return environment


def main() -> int:
    """解析已发布资源并以原字节码入口启动对应平台的移动端打包。

    返回：
        原打包脚本的退出码；解析或启动失败时返回 1。

    异常：
        无；预期外部错误转为中文控制台日志和描述行。

    约束与副作用：
        会运行 Git 读取 CDN 临时快照并启动完整 Unity 打包流程。
    """
    platform_name = os.environ.get("RES_PLATFORM", "").strip().lower()
    try:
        settings = load_platform(platform_name)
        if settings is None:
            raise RuntimeError(f"平台配置里没有 {platform_name}")
        inputs = resolve_published_package_inputs(platform_name, settings)
        print(
            "[package_release] 已发布资源快照：平台={0}，CDN提交={1}，"
            "资源提交={2}，资源版本={3}，入口={4}".format(
                platform_name,
                inputs.cdn_commit,
                inputs.resource_commit,
                inputs.resource_version,
                inputs.entry_url,
            ),
            flush=True,
        )
        environment = build_packager_environment(inputs)
        result = subprocess.run(
            [sys.executable, str(PACKAGE_SCRIPTS[platform_name])],
            env=environment,
            check=False,
        )
        return result.returncode
    except (OSError, RuntimeError) as error:
        print(f"[package_release] {error}", file=sys.stderr)
        print("[结果] 失败：无法解析已发布资源，原因见控制台", flush=True)
        return 1


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        configurable_stream = cast(Any, _stream)
        if hasattr(_stream, "reconfigure"):
            configurable_stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
