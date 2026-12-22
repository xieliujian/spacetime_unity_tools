"""Jenkins iOS 独立包入口：导出 Unity Xcode 工程并在 macOS 上生成 IPA。

用法：
    python run_package_ios.py

流程：同步 iOS 资源仓库到 StreamingAssets，调用 Unity 导出 Xcode 工程，默认使用
xcodebuild 生成未签名 IPA；设置 IOS_SIGNING_MODE=signed 后可通过 Jenkins 凭据环境变量执行
archive 与 exportArchive。最终 IPA 带时间戳发布到本机下载站，并由 Jenkins 归档。

常用环境变量：
    UNITY_EXE、XCODEBUILD_EXE、IOS_SIGNING_MODE、IOS_TEAM_ID、IOS_EXPORT_METHOD、
    IOS_PROVISIONING_PROFILE_SPECIFIER、DOWNLOAD_ROOT、DOWNLOAD_MAX_VERSIONS、
    IOS_XCODE_MAX_VERSIONS。
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))
from package.csc_rsp import debug_define_response_file  # noqa: E402
from platform_config import github_git_config_args, load_platform, remote_url_for_host  # noqa: E402
from resource_hotupdate.package_inputs import (  # noqa: E402
    validate_entry_url,
    write_hotupdate_runtime_inputs,
)

TEMPLATE_SUBMODULES = (
    "client/spacetime_unity_tools",
    "client/spacetime_unity_packages",
)
UNITY_EXECUTE_METHOD = "ST.Core.PlayerBuilder.BuildIOS"
PROJECT_RELATIVE = "client/project"
CONFIG_RELATIVE = "client/project/BuildConfig.json"
STREAMING_RELATIVE = "client/project/Assets/StreamingAssets"
OUT_RELATIVE = "out/ios"
JENKINS_ARTIFACTS_RELATIVE = "jenkins_artifacts/ios"
DOWNLOAD_PUBLISHER = MODULE_DIR / "download" / "publish.rb"
IOS_XCODE_EXPORT_DIR_PATTERN = re.compile(r"^\d{4}_\d{2}_\d{2}_\d{6}$")
IOS_XCODE_ARCHIVE_PATTERN = re.compile(r"^game_(\d{4}_\d{2}_\d{2}_\d{6})_xcode\.zip$")
IOS_LAUNCH_BACKGROUND_COLOR = "LaunchBackground"
IOS_LAUNCH_WHITE_IMAGE_NAME = "LaunchWhite"
IOS_LAUNCH_WHITE_IMAGE_FILE = "LaunchWhite.png"
IOS_LAUNCH_WHITE_IMAGE_SIZE = 2048
IOS_LAUNCH_INFO_PLIST = "Info.plist"
IOS_LAUNCH_ASSET_CATALOG_RELATIVE = "Unity-iPhone/Images.xcassets"
IOS_LEGACY_LAUNCH_IMAGE_PATTERN = "LaunchScreen-*.png"
LOG_SUFFIX = "_ios.log"
LOG_TAIL_LINES = 40
TRUE_VALUES = {"1", "true", "yes", "on"}
RESOURCE_COMMIT_PATTERN = re.compile(r"^[0-9a-fA-F]{40}$")
RESOURCE_COMMIT_ENV = "RESOURCE_COMMIT"
RESOURCE_VERSION_ENV = "RESOURCE_VERSION"
HOTUPDATE_ENTRY_URL_ENV = "HOTUPDATE_ENTRY_URL"
HOTUPDATE_FALLBACK_ENTRY_URLS_ENV = "HOTUPDATE_FALLBACK_ENTRY_URLS"
EMPTY_BASELINE_ENV = "HOTUPDATE_TEST_EMPTY_BASELINE"
INT32_MAX = 2**31 - 1
PACKAGE_EXCLUDED_NAMES = frozenset(
    {
        ".DS_Store",
        ".git",
        ".gitattributes",
        ".github",
        ".gitignore",
        ".svn",
        "README.md",
    }
)


class IOSPackageDefaults:
    """iOS 打包入口的默认参数常量。"""

    MAC_UNITY_EXE = "/Applications/Unity/Hub/Editor/2022.3.35f1/Unity.app/Contents/MacOS/Unity"
    XCODEBUILD_EXE = "/usr/bin/xcodebuild"
    DITTO_EXE = "/usr/bin/ditto"
    RESOURCE_REPO = "https://github.com/xieliujian/spacetime_game_template_res_ios.git"
    RESOURCE_DIR = "BuildRes_ios"
    PRODUCT_NAME = "game"
    SIGNING_MODE = "unsigned"
    EXPORT_METHOD = "development"
    DOWNLOAD_ROOT = "/Users/xieliujian/package-downloads"
    DOWNLOAD_MAX_VERSIONS = "10"
    XCODE_MAX_VERSIONS = "1"


def _find_template_root(start: Path) -> Path | None:
    """向上查找模板仓库根目录：同时存在 design/table 与 client/spacetime_unity_tools。"""
    for candidate in (start, *start.parents):
        has_table = (candidate / "design" / "table").is_dir()
        has_tools = (candidate / "client" / "spacetime_unity_tools").is_dir()
        if has_table and has_tools:
            return candidate
    return None


def _report(text: str) -> None:
    """输出 Jenkins 描述行，构建列表会显示这行内容。"""
    print("[结果] " + text, flush=True)


def _run(
    command: list[str],
    cwd: Path,
    extra_env: dict[str, str] | None = None,
    log_path: Path | None = None,
) -> None:
    """执行命令，失败时抛出异常；传入 log_path 时把输出同时写入日志文件。"""
    print("[run_package_ios] " + " ".join(command), flush=True)
    if log_path is None:
        subprocess.run(command, cwd=cwd, check=True, env=extra_env)
        return

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", errors="replace") as log_file:
        log_file.write("$ " + " ".join(command) + "\n")
        log_file.flush()
        subprocess.run(
            command,
            cwd=cwd,
            check=True,
            env=extra_env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )


def _print_log_tail(log_path: Path) -> None:
    """打印 Unity/Xcode 日志尾部，便于 Jenkins 控制台定位失败原因。"""
    is_log_exists = log_path.is_file()
    if not is_log_exists:
        return

    content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    start_index = max(0, len(content) - LOG_TAIL_LINES)
    for line in content[start_index:]:
        print(line, flush=True)


def _is_enabled(env_name: str, default_value: str) -> bool:
    """读取布尔环境变量，支持 1/true/yes/on 视为开启。"""
    value = os.environ.get(env_name, default_value).strip().lower()
    return value in TRUE_VALUES


def _read_positive_int_env(env_name: str, default_value: str) -> int:
    """读取正整数环境变量，缺省时使用默认值。"""
    value = os.environ.get(env_name, default_value).strip()
    try:
        parsed = int(value)
    except ValueError as error:
        raise RuntimeError(f"{env_name} 必须是正整数: {value}") from error
    if parsed <= 0:
        raise RuntimeError(f"{env_name} 必须是正整数: {value}")
    return parsed


def _prune_xcode_exports(
    export_root: Path,
    max_versions: int,
    current_timestamp: str | None = None,
) -> list[Path]:
    """按时间戳保留最近若干份 Xcode 导出，连同 project-only 压缩包一起清理。"""
    if max_versions <= 0:
        raise ValueError("Xcode 导出保留数量必须大于 0")
    is_export_root_exists = export_root.is_dir()
    if not is_export_root_exists:
        return []

    exports: dict[str, list[Path]] = {}
    for item in export_root.iterdir():
        is_symlink = item.is_symlink()
        if is_symlink:
            continue
        if item.is_dir():
            is_timestamp_dir = IOS_XCODE_EXPORT_DIR_PATTERN.fullmatch(item.name) is not None
            if is_timestamp_dir:
                exports.setdefault(item.name, []).append(item)
            continue
        if not item.is_file():
            continue
        archive_match = IOS_XCODE_ARCHIVE_PATTERN.fullmatch(item.name)
        if archive_match is not None:
            exports.setdefault(archive_match.group(1), []).append(item)

    timestamps = sorted(exports, reverse=True)
    if current_timestamp is None:
        kept_timestamps = set(timestamps[:max_versions])
    else:
        older_timestamps = [item for item in timestamps if item != current_timestamp]
        kept_timestamps = {current_timestamp, *older_timestamps[: max_versions - 1]}

    removed: list[Path] = []
    for timestamp in timestamps:
        if timestamp in kept_timestamps:
            continue
        for item in exports[timestamp]:
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
            removed.append(item)
    return removed


def _reset_artifact_staging(staging_dir: Path) -> None:
    """清空本次 Jenkins 归档暂存目录并重新创建，避免重复归档上一轮产物。"""
    if staging_dir.is_symlink():
        staging_dir.unlink()
    elif staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)


def _stage_jenkins_artifact(staging_dir: Path, artifact: Path) -> Path:
    """把本次生成的单个 IPA 或工程压缩包复制到归档暂存目录并返回目标路径。"""
    if not artifact.is_file():
        raise RuntimeError(f"Jenkins 归档产物不存在：{artifact}")
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_path = staging_dir / artifact.name
    shutil.copy2(artifact, staged_path)
    print(f"[run_package_ios] Jenkins 本次归档产物：{staged_path}", flush=True)
    return staged_path


def _ensure_xcode_ready(xcodebuild_exe: Path) -> None:
    """预检 Xcode 命令行是否可用，许可未同意时在耗时导出前给出明确处理命令。"""
    if _is_enabled("IOS_SKIP_XCODE_PREFLIGHT", "false"):
        return
    try:
        completed = subprocess.run(
            [str(xcodebuild_exe), "-showsdks"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise RuntimeError(f"无法执行 xcodebuild：{error}") from error
    if completed.returncode != 0:
        output = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = output[-1] if output else "未知错误"
        raise RuntimeError(
            "Xcode 命令行不可用；许可未同意时请先执行 sudo xcodebuild -license accept。"
            + detail
        )


def _build_ipa_name(timestamp: str, build_mode: str, signing_mode: str) -> tuple[str, str]:
    """生成区分 Debug/Release 与签名模式的 IPA 文件名和下载站变体标签。"""
    if signing_mode == "signed":
        return f"game_{timestamp}_{build_mode}.ipa", build_mode
    return f"game_{timestamp}_{build_mode}_unsigned.ipa", f"{build_mode}_unsigned"


def _configure_ios_automatic_signing(xcodeproj: Path) -> None:
    """把 Unity 导出的 Manual 配置改为 Automatic，供 Xcode 自动管理设备描述文件。"""
    pbxproj_path = xcodeproj / "project.pbxproj"
    if not pbxproj_path.is_file():
        return
    content = pbxproj_path.read_text(encoding="utf-8")
    updated = content.replace("ProvisioningStyle = Manual;", "ProvisioningStyle = Automatic;")
    if updated == content:
        return
    pbxproj_path.write_text(updated, encoding="utf-8", newline="\n")
    print("[run_package_ios] 已将 Xcode 工程切换为自动签名", flush=True)


def _read_package_hotupdate_inputs(
    is_debug_enabled: bool,
    allow_empty_baseline_for_debug: bool,
) -> tuple[str, int, str]:
    """读取并校验 iOS 打包所需的固定资源提交、版本和入口地址。"""
    if allow_empty_baseline_for_debug and not is_debug_enabled:
        raise RuntimeError("HOTUPDATE_TEST_EMPTY_BASELINE 只允许 Debug 构建")

    commit = os.environ.get(RESOURCE_COMMIT_ENV, "").strip()
    if RESOURCE_COMMIT_PATTERN.fullmatch(commit) is None:
        raise RuntimeError("RESOURCE_COMMIT 必须是完整 40 位 Git 提交 SHA")

    version_text = os.environ.get(RESOURCE_VERSION_ENV, "").strip()
    try:
        package_version = int(version_text)
    except ValueError as error:
        raise RuntimeError("RESOURCE_VERSION 必须是正整数") from error
    if (
        not 1 <= package_version <= INT32_MAX
        or str(package_version) != version_text
    ):
        raise RuntimeError("RESOURCE_VERSION 必须是正整数")

    entry_url = os.environ.get(HOTUPDATE_ENTRY_URL_ENV, "").strip()
    if not entry_url:
        raise RuntimeError("HOTUPDATE_ENTRY_URL 不能为空")
    try:
        entry_url = validate_entry_url(entry_url)
    except ValueError as error:
        raise RuntimeError(f"HOTUPDATE_ENTRY_URL 非法: {error}") from error
    return commit.lower(), package_version, entry_url


def _validate_entry_url_for_build(entry_url: str, is_debug_enabled: bool) -> None:
    """Release 包只允许 HTTPS，Debug 测试包允许配置的内网 HTTP。"""
    scheme = urlsplit(entry_url).scheme.lower()
    if not is_debug_enabled and scheme == "http":
        raise RuntimeError("Release 构建的 HOTUPDATE_ENTRY_URL 必须使用 HTTPS")


def _read_fallback_entry_urls() -> tuple[str, ...]:
    """读取打包器注入的换行分隔备用入口并逐项校验。"""
    raw_value = os.environ.get(HOTUPDATE_FALLBACK_ENTRY_URLS_ENV, "").strip()
    if not raw_value:
        return ()
    result: list[str] = []
    for line in raw_value.splitlines():
        value = line.strip()
        if not value:
            continue
        try:
            result.append(validate_entry_url(value))
        except ValueError as error:
            raise RuntimeError(f"HOTUPDATE_FALLBACK_ENTRY_URLS 非法: {error}") from error
    return tuple(result)


def _select_entry_urls_for_build(
    entry_url: str, fallback_entry_urls: tuple[str, ...], is_debug_enabled: bool
) -> tuple[str, ...]:
    """Debug 保留本地优先列表，Release 只保留 HTTPS 候选且至少保留一个。"""
    candidates: list[str] = []
    for value in (entry_url, *fallback_entry_urls):
        if not is_debug_enabled and urlsplit(value).scheme.lower() != "https":
            continue
        _validate_entry_url_for_build(value, is_debug_enabled)
        if value not in candidates:
            candidates.append(value)
    if not candidates:
        raise RuntimeError("Release 构建的 HOTUPDATE_ENTRY_URL 必须使用 HTTPS")
    return tuple(candidates)


def _clear_directory(directory: Path) -> None:
    """清空打包生成的 StreamingAssets，避免旧提交资源进入内部清单。"""
    if not directory.is_dir():
        return
    for item in directory.iterdir():
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()


def _extract_git_archive(archive_path: Path, export_dir: Path) -> None:
    """把 Git tar 归档安全解包到临时目录，并拒绝链接和逃逸路径。"""
    with tarfile.open(archive_path, "r:") as archive:
        for member in archive.getmembers():
            member_path = PurePosixPath(member.name)
            has_escape = (
                member_path.is_absolute()
                or "\\" in member.name
                or any(part in {"", ".", ".."} for part in member_path.parts)
            )
            if has_escape:
                raise ValueError("BuildRes 提交包含非法归档路径: " + member.name)
            if member.issym() or member.islnk():
                raise ValueError("BuildRes 提交不允许符号链接: " + member.name)
            target_path = export_dir.joinpath(*member_path.parts)
            if member.isdir():
                target_path.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ValueError("BuildRes 提交包含不支持的归档成员: " + member.name)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError("BuildRes 归档成员无法读取: " + member.name)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            with source, target_path.open("wb") as target:
                shutil.copyfileobj(source, target)


def _export_git_commit(
    resource_dir: Path,
    resource_commit: str,
    export_root: Path,
    git_base: list[str],
) -> Path:
    """从固定提交导出隔离资源树，避免工作副本残留文件入包。"""
    archive_path = export_root / "source.tar"
    export_dir = export_root / "content"
    export_dir.mkdir()
    _run(
        [
            *git_base,
            "-C",
            str(resource_dir),
            "archive",
            "--format=tar",
            "--output",
            str(archive_path),
            resource_commit,
        ],
        resource_dir,
    )
    _extract_git_archive(archive_path, export_dir)
    return export_dir


def _copy_exported_resources(export_dir: Path, streaming_dir: Path) -> None:
    """只复制固定提交中的资源内容，不携带仓库说明和忽略规则文件。"""
    for item in export_dir.iterdir():
        if item.name in PACKAGE_EXCLUDED_NAMES:
            continue
        target = streaming_dir / item.name
        if item.is_dir():
            shutil.copytree(
                item,
                target,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(*PACKAGE_EXCLUDED_NAMES),
            )
        else:
            shutil.copy2(item, target)


def _sync_resources(root: Path, work_root: Path, resource_commit: str) -> None:
    """把指定 iOS BuildRes 提交物化到 StreamingAssets，Unity 会将它打进 IPA。"""
    platform_settings = load_platform("ios") or {}
    resource_repo = remote_url_for_host(
        platform_settings.get("resource_repo", IOSPackageDefaults.RESOURCE_REPO)
    )
    resource_dir_name = platform_settings.get("resource_dir", IOSPackageDefaults.RESOURCE_DIR)
    resource_dir = work_root / resource_dir_name
    git_base = ["git", *github_git_config_args()]
    is_repo_exists = (resource_dir / ".git").exists()
    if is_repo_exists:
        _run([*git_base, "-C", str(resource_dir), "fetch", "origin", "main"], resource_dir)
    else:
        _run([*git_base, "clone", "--branch", "main", resource_repo, str(resource_dir)], work_root)
    _run([*git_base, "-C", str(resource_dir), "checkout", "--force", resource_commit], resource_dir)
    _run([*git_base, "-C", str(resource_dir), "clean", "-fd"], resource_dir)
    completed = subprocess.run(
        [*git_base, "-C", str(resource_dir), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    if completed.stdout.strip().lower() != resource_commit.lower():
        raise RuntimeError("iOS 资源提交校验失败")

    streaming_dir = root / STREAMING_RELATIVE
    with tempfile.TemporaryDirectory(prefix=resource_dir_name + ".export-", dir=work_root) as temp_root:
        export_dir = _export_git_commit(
            resource_dir, resource_commit, Path(temp_root), git_base
        )
        streaming_dir.mkdir(parents=True, exist_ok=True)
        _clear_directory(streaming_dir)
        _copy_exported_resources(export_dir, streaming_dir)
    print("[run_package_ios] 资源已同步到 " + str(streaming_dir), flush=True)


def _write_hotupdate_runtime_inputs(
    root: Path,
    package_version: int,
    entry_url: str,
    allow_empty_baseline_for_debug: bool,
    fallback_entry_urls: tuple[str, ...] = (),
) -> None:
    """把热更运行配置和最终包内清单写入 iOS StreamingAssets。"""
    effective_version = 0 if allow_empty_baseline_for_debug else package_version
    write_hotupdate_runtime_inputs(
        root / STREAMING_RELATIVE,
        effective_version,
        entry_url,
        fallback_entry_urls=fallback_entry_urls,
        allow_empty_baseline_for_debug=allow_empty_baseline_for_debug,
    )
    print(
        "[run_package_ios] 已生成 hotupdate.json 与 internal_file_list.txt，"
        f"逻辑基线 {effective_version}，空基线测试={allow_empty_baseline_for_debug}",
        flush=True,
    )


def _find_xcodeproj(project_dir: Path) -> Path:
    """在 Unity 导出目录中定位 Xcode 工程，优先选择 Unity-iPhone.xcodeproj。"""
    direct_candidates = sorted(project_dir.glob("*.xcodeproj"))
    preferred = project_dir / "Unity-iPhone.xcodeproj"
    if preferred.is_dir():
        return preferred
    if direct_candidates:
        return direct_candidates[0]
    recursive_candidates = sorted(project_dir.rglob("*.xcodeproj"))
    if recursive_candidates:
        return recursive_candidates[0]
    raise RuntimeError(f"Unity 导出目录中没有找到 .xcodeproj：{project_dir}")


def _configure_ios_hotupdate_network(project_dir: Path, is_debug_enabled: bool) -> None:
    """只在 Debug 包允许访问内网 HTTP 更新服务，并声明本地网络用途。"""
    if not is_debug_enabled:
        return
    info_path = project_dir / IOS_LAUNCH_INFO_PLIST
    if not info_path.is_file():
        raise RuntimeError(f"Xcode 工程缺少 Info.plist：{info_path}")
    with info_path.open("rb") as info_file:
        info = plistlib.load(info_file)
    transport = dict(info.get("NSAppTransportSecurity", {}))
    transport["NSAllowsArbitraryLoads"] = True
    info["NSAppTransportSecurity"] = transport
    info["NSLocalNetworkUsageDescription"] = "用于连接局域网资源更新测试服务"
    with info_path.open("wb") as info_file:
        plistlib.dump(info, info_file, sort_keys=False)


def _apply_ios_launch_screen_background(project_dir: Path, build_version: str) -> None:
    """系统启动屏只显示纯白背景，首张图由原生占位层和游戏 SplashPanel 无缝接管。"""
    info_path = project_dir / IOS_LAUNCH_INFO_PLIST
    is_info_exists = info_path.is_file()
    if not is_info_exists:
        raise RuntimeError(f"Xcode 工程缺少 Info.plist：{info_path}")

    try:
        with info_path.open("rb") as info_file:
            info = plistlib.load(info_file)
    except (OSError, plistlib.InvalidFileException) as error:
        raise RuntimeError(f"读取 Xcode Info.plist 失败：{error}") from error

    for key in list(info):
        is_storyboard_key = key.startswith("UILaunchStoryboardName")
        if is_storyboard_key:
            del info[key]

    # iOS 26.5 真机最小原生探针验证：只配置 UIColorName 时，系统启动屏会在原生初始化前持续黑屏。
    # 同时配置 UIImageName 并引用包根目录的松散 LaunchWhite.png 后，同一探针的启动屏全程纯白。
    info["UILaunchScreen"] = {
        "UIColorName": IOS_LAUNCH_BACKGROUND_COLOR,
        "UIImageName": IOS_LAUNCH_WHITE_IMAGE_NAME,
    }
    info["CFBundleVersion"] = build_version
    with info_path.open("wb") as info_file:
        plistlib.dump(info, info_file, sort_keys=False)

    asset_catalog = project_dir / IOS_LAUNCH_ASSET_CATALOG_RELATIVE
    is_catalog_exists = asset_catalog.is_dir()
    if not is_catalog_exists:
        raise RuntimeError(f"Xcode 工程缺少资源目录：{asset_catalog}")

    white_components = {
        "red": "1.000",
        "green": "1.000",
        "blue": "1.000",
        "alpha": "1.000",
    }
    colorset_dir = asset_catalog / (IOS_LAUNCH_BACKGROUND_COLOR + ".colorset")
    colorset_dir.mkdir(parents=True, exist_ok=True)
    contents = {
        "colors": [
            {
                "idiom": "universal",
                "color": {"color-space": "srgb", "components": white_components},
            },
            {
                "idiom": "universal",
                "appearances": [{"appearance": "luminosity", "value": "dark"}],
                "color": {"color-space": "srgb", "components": white_components},
            },
        ],
        "info": {"author": "xcode", "version": 1},
    }
    contents_path = colorset_dir / "Contents.json"
    contents_path.write_text(
        json.dumps(contents, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    # Unity 导出的 LaunchScreen-iPhone/iPad.storyboard 引用三张 1x1 占位 PNG。
    # 这些 PNG 原像素实测为 RGB(35,31,32)，storyboard 使用 scaleAspectFill 会将它们铺成整屏近黑色。
    # 即使 Info.plist 已删除 UILaunchStoryboardName，也统一覆盖为纯白，封死旧缓存或系统回退路径。
    white_png = _build_solid_png_bytes(1, 1, (255, 255, 255, 255))
    legacy_images = sorted(project_dir.glob(IOS_LEGACY_LAUNCH_IMAGE_PATTERN))
    for image_path in legacy_images:
        image_path.write_bytes(white_png)
    if legacy_images:
        print(
            "[run_package_ios] 已覆盖旧启动占位 PNG 为纯白："
            + ", ".join(path.name for path in legacy_images),
            flush=True,
        )

    _add_ios_loose_launch_white_image(project_dir)


def _add_ios_loose_launch_white_image(project_dir: Path) -> None:
    """写入并登记包根目录松散白色 PNG，供 UILaunchScreen.UIImageName 引用。

    该文件必须作为松散资源进入 .app 根目录，不能只放进 Images.xcassets：
    iOS 26 的启动快照生成器会按 UIImageName 直接在包根目录查找它。
    同时 Xcode 只拷贝 pbxproj 资源构建阶段登记过的文件，因此文件落盘后还要补四项 Xcode 记录。
    """
    image_path = project_dir / IOS_LAUNCH_WHITE_IMAGE_FILE
    # 2048×2048 纯白 @1x 足以完整覆盖所有 iPhone/iPad，压缩后仅约 21 KB。
    white_png = _build_solid_png_bytes(
        IOS_LAUNCH_WHITE_IMAGE_SIZE,
        IOS_LAUNCH_WHITE_IMAGE_SIZE,
        (255, 255, 255, 255),
    )
    image_path.write_bytes(white_png)

    xcodeproj = _find_xcodeproj(project_dir)
    pbxproj_path = xcodeproj / "project.pbxproj"
    content = pbxproj_path.read_text(encoding="utf-8")
    build_comment = f"{IOS_LAUNCH_WHITE_IMAGE_FILE} in Resources"
    if f"/* {build_comment} */" in content:
        print("[run_package_ios] Xcode 工程已登记松散启动白图 " + IOS_LAUNCH_WHITE_IMAGE_FILE, flush=True)
        return

    file_ref_id = hashlib.sha1(b"com.spacetime.LaunchWhite.fileRef").hexdigest()[:24].upper()
    build_file_id = hashlib.sha1(b"com.spacetime.LaunchWhite.buildFile").hexdigest()[:24].upper()

    # 1) PBXBuildFile：让资源构建阶段有可执行的构建项。
    build_section_marker = "/* Begin PBXBuildFile section */\n"
    build_entry = (
        f"\t\t{build_file_id} /* {build_comment} */ = {{isa = PBXBuildFile; "
        f"fileRef = {file_ref_id} /* {IOS_LAUNCH_WHITE_IMAGE_FILE} */; }};\n"
    )
    if build_section_marker not in content:
        raise RuntimeError("Xcode 工程缺少 PBXBuildFile 段，无法登记现场启动白图")
    content = content.replace(build_section_marker, build_section_marker + build_entry, 1)

    # 2) PBXFileReference：把 LaunchWhite.png 指向 Xcode 工程根目录（SOURCE_ROOT）。
    file_ref_marker = "/* Begin PBXFileReference section */\n"
    file_ref_entry = (
        f"\t\t{file_ref_id} /* {IOS_LAUNCH_WHITE_IMAGE_FILE} */ = {{isa = PBXFileReference; "
        f"lastKnownFileType = image.png; path = {IOS_LAUNCH_WHITE_IMAGE_FILE}; sourceTree = SOURCE_ROOT; }};\n"
    )
    if file_ref_marker not in content:
        raise RuntimeError("Xcode 工程缺少 PBXFileReference 段，无法登记现场启动白图")
    content = content.replace(file_ref_marker, file_ref_marker + file_ref_entry, 1)

    # 3) PBXGroup：把文件挂到现有 Unity 启动资源分组，便于 Xcode 管理且不会改变相对路径。
    group_start = content.find("/* Begin PBXGroup section */")
    group_end = content.find("/* End PBXGroup section */", group_start)
    if group_start < 0 or group_end < 0:
        raise RuntimeError("Xcode 工程缺少 PBXGroup 段，无法登记现场启动白图")
    group_section = content[group_start:group_end]
    group_match = re.search(
        r"^(\s*)[0-9A-F]{24} /\* LaunchScreen-iPhoneLandscape\.png \*/,\n",
        group_section,
        flags=re.MULTILINE,
    )
    if group_match is None:
        raise RuntimeError("Xcode 工程找不到 Unity 启动资源分组，无法登记现场启动白图")
    group_insert_at = group_match.end()
    group_insert = f"{group_match.group(1)}{file_ref_id} /* {IOS_LAUNCH_WHITE_IMAGE_FILE} */,\n"
    group_section = group_section[:group_insert_at] + group_insert + group_section[group_insert_at:]
    content = content[:group_start] + group_section + content[group_end:]

    # 4) PBXResourcesBuildPhase：将构建项加入 Unity-iPhone 的 Copy Bundle Resources。
    resource_start = content.find("/* Begin PBXResourcesBuildPhase section */")
    resource_end = content.find("/* End PBXResourcesBuildPhase section */", resource_start)
    if resource_start < 0 or resource_end < 0:
        raise RuntimeError("Xcode 工程缺少 PBXResourcesBuildPhase 段，无法登记现场启动白图")
    resource_section = content[resource_start:resource_end]
    resource_match = re.search(
        r"^(\s*)[0-9A-F]{24} /\* LaunchScreen-iPhoneLandscape\.png in Resources \*/,\n",
        resource_section,
        flags=re.MULTILINE,
    )
    if resource_match is None:
        raise RuntimeError("Xcode 工程找不到 Unity 启动资源构建项，无法登记现场启动白图")
    resource_insert_at = resource_match.end()
    resource_insert = f"{resource_match.group(1)}{build_file_id} /* {build_comment} */,\n"
    resource_section = (
        resource_section[:resource_insert_at] + resource_insert + resource_section[resource_insert_at:]
    )
    content = content[:resource_start] + resource_section + content[resource_end:]
    pbxproj_path.write_text(content, encoding="utf-8", newline="\n")
    print("[run_package_ios] 已登记包根目录松散启动白图 " + IOS_LAUNCH_WHITE_IMAGE_FILE, flush=True)


def _build_solid_png_bytes(width: int, height: int, rgba: tuple[int, int, int, int]) -> bytes:
    """生成单色 RGBA PNG，供覆盖 Unity 旧启动占位图使用，不依赖第三方图像库。"""
    row = bytes(rgba) * width
    raw_scanlines = b"".join(b"\x00" + row for _ in range(height))

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        checksum = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", checksum)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw_scanlines, level=9))
        + _chunk(b"IEND", b"")
    )


def _find_exported_ipa(export_dir: Path) -> Path:
    """查找 exportArchive 产出的 IPA 文件，未找到时抛出异常。"""
    candidates = sorted(export_dir.glob("*.ipa"))
    if not candidates:
        raise RuntimeError(f"xcodebuild 导出目录中没有 IPA：{export_dir}")
    return candidates[0]


def _compress_app_to_ipa(ditto_exe: Path, app_path: Path, ipa_path: Path, staging_dir: Path) -> None:
    """把 .app 放入 Payload 并使用 macOS ditto 压缩为 IPA，保留权限与符号链接。"""
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    payload_dir = staging_dir / "Payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(app_path, payload_dir / app_path.name, symlinks=True)
    ipa_path.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [str(ditto_exe), "-c", "-k", "--sequesterRsrc", "--keepParent", "Payload", str(ipa_path)],
        staging_dir,
    )


def _build_unsigned_ipa(
    xcodeproj: Path,
    project_dir: Path,
    out_dir: Path,
    ipa_path: Path,
    configuration: str,
    xcodebuild_exe: Path,
    ditto_exe: Path,
    xcode_log: Path,
) -> None:
    """使用禁用签名的 xcodebuild build 生成 .app，再封装成未签名 IPA。"""
    target_name = xcodeproj.stem
    build_root = out_dir / "build"
    products_dir = build_root / f"{configuration}-iphoneos"
    obj_dir = out_dir / "build_intermediates"
    _run(
        [
            str(xcodebuild_exe),
            "-project",
            str(xcodeproj),
            "-target",
            target_name,
            "-configuration",
            configuration,
            "-sdk",
            "iphoneos",
            f"SYMROOT={build_root}",
            f"OBJROOT={obj_dir}",
            "CODE_SIGNING_ALLOWED=NO",
            "CODE_SIGNING_REQUIRED=NO",
            "CODE_SIGN_IDENTITY=",
            "build",
        ],
        project_dir,
        log_path=xcode_log,
    )
    app_path = products_dir / f"{target_name}.app"
    if not app_path.is_dir():
        app_candidates = sorted(path for path in build_root.rglob("*.app") if path.is_dir())
        if not app_candidates:
            raise RuntimeError(f"xcodebuild 未生成 .app：{products_dir}")
        app_path = app_candidates[0]
    _compress_app_to_ipa(ditto_exe, app_path, ipa_path, out_dir / "_ipa_staging")
    shutil.rmtree(out_dir / "_ipa_staging", ignore_errors=True)


def _read_bundle_identifier(config_path: Path) -> str:
    """从 BuildConfig.json 读取 bundleIdentifier，缺失时返回默认标识。"""
    import json

    if not config_path.is_file():
        return "com.spacetime.template"
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "com.spacetime.template"
    if not isinstance(data, dict):
        return "com.spacetime.template"
    value = data.get("bundleIdentifier")
    return value.strip() if isinstance(value, str) and value.strip() else "com.spacetime.template"


def _build_signed_ipa(
    xcodeproj: Path,
    project_dir: Path,
    out_dir: Path,
    ipa_dir: Path,
    configuration: str,
    xcodebuild_exe: Path,
    xcode_log: Path,
    config_path: Path,
) -> Path:
    """使用 Jenkins 凭据环境变量执行 archive 与 exportArchive，生成已签名 IPA。"""
    team_id = os.environ.get("IOS_TEAM_ID", "").strip()
    is_team_missing = not team_id
    if is_team_missing:
        raise RuntimeError("已签名构建必须设置 IOS_TEAM_ID")
    export_method = os.environ.get(
        "IOS_EXPORT_METHOD", IOSPackageDefaults.EXPORT_METHOD
    ).strip()
    profile = os.environ.get("IOS_PROVISIONING_PROFILE_SPECIFIER", "").strip()
    identity = os.environ.get("IOS_CODE_SIGN_IDENTITY", "").strip()
    device_id = os.environ.get("IOS_DEVICE_ID", "").strip()
    bundle_identifier = os.environ.get("IOS_BUNDLE_IDENTIFIER", "").strip() or _read_bundle_identifier(config_path)
    target_name = xcodeproj.stem
    archive_path = out_dir / f"{target_name}.xcarchive"
    destination = (
        f"platform=iOS,id={device_id}" if device_id else "generic/platform=iOS"
    )

    archive_command = [
        str(xcodebuild_exe),
        "-project",
        str(xcodeproj),
        "-scheme",
        target_name,
        "-configuration",
        configuration,
        "-destination",
        destination,
        "-archivePath",
        str(archive_path),
        "-allowProvisioningUpdates",
        f"DEVELOPMENT_TEAM={team_id}",
    ]
    if profile:
        archive_command.extend(["CODE_SIGN_STYLE=Manual", f"PROVISIONING_PROFILE_SPECIFIER={profile}"])
    else:
        _configure_ios_automatic_signing(xcodeproj)
        archive_command.append("CODE_SIGN_STYLE=Automatic")
        if device_id:
            archive_command.append("-allowProvisioningDeviceRegistration")
    if identity:
        archive_command.append(f"CODE_SIGN_IDENTITY={identity}")
    archive_command.append("archive")
    _run(archive_command, project_dir, log_path=xcode_log)

    export_options: dict[str, object] = {
        "method": export_method,
        "teamID": team_id,
        "signingStyle": "manual" if profile else "automatic",
        "compileBitcode": False,
        "stripSwiftSymbols": True,
    }
    if profile:
        export_options["provisioningProfiles"] = {bundle_identifier: profile}
    export_options_path = out_dir / "ExportOptions.plist"
    with export_options_path.open("wb") as plist_file:
        plistlib.dump(export_options, plist_file)

    if ipa_dir.exists():
        shutil.rmtree(ipa_dir)
    ipa_dir.mkdir(parents=True, exist_ok=True)
    _run(
        [
            str(xcodebuild_exe),
            "-exportArchive",
            "-archivePath",
            str(archive_path),
            "-exportOptionsPlist",
            str(export_options_path),
            "-exportPath",
            str(ipa_dir),
            "-allowProvisioningUpdates",
        ],
        project_dir,
        log_path=xcode_log,
    )
    return _find_exported_ipa(ipa_dir)


def _publish_artifact(
    root: Path,
    ipa_path: Path,
    timestamp: str,
    build_number: str,
    variant: str,
) -> None:
    """把本次 IPA 发布到本机下载站，文件名和版本目录均带时间戳。"""
    if _is_enabled("DOWNLOAD_PUBLISH_DISABLED", "false"):
        print("[run_package_ios] 已禁用下载站发布", flush=True)
        return

    ruby_exe = os.environ.get("RUBY_EXE", "").strip() or shutil.which("ruby") or "/usr/bin/ruby"
    is_ruby_missing = not Path(ruby_exe).is_file()
    if is_ruby_missing:
        raise RuntimeError("找不到 Ruby，无法发布 IPA 到下载站: " + ruby_exe)
    download_root = os.environ.get("DOWNLOAD_ROOT", IOSPackageDefaults.DOWNLOAD_ROOT).strip()
    max_versions = os.environ.get(
        "DOWNLOAD_MAX_VERSIONS", IOSPackageDefaults.DOWNLOAD_MAX_VERSIONS
    ).strip()
    command = [
        ruby_exe,
        str(DOWNLOAD_PUBLISHER),
        "--platform",
        "ios",
        "--source",
        str(ipa_path),
        "--root",
        download_root,
        "--product",
        IOSPackageDefaults.PRODUCT_NAME,
        "--timestamp",
        timestamp,
        "--build-number",
        build_number,
        "--max-versions",
        max_versions,
    ]
    if variant:
        command.extend(["--variant", variant])
    _run(command, root)


def main() -> int:
    """导出 Xcode 工程、生成 IPA 并发布到本机下载站。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_package_ios] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    work_root = root.parent
    artifact_staging_dir = work_root / JENKINS_ARTIFACTS_RELATIVE
    try:
        _reset_artifact_staging(artifact_staging_dir)
    except OSError as error:
        print(f"[run_package_ios] 无法清理 Jenkins 归档暂存目录：{error}", file=sys.stderr)
        _report("失败：无法清理 Jenkins 归档暂存目录")
        return 1

    if sys.platform != "darwin":
        print("[run_package_ios] iOS 打包只能在 macOS 上执行", file=sys.stderr)
        _report("失败：iOS 打包需要 macOS 节点")
        return 1

    if not _is_enabled("BUILD_IOS", "true"):
        _report("失败：未勾选 BUILD_IOS")
        return 1

    xcodebuild_exe = Path(os.environ.get("XCODEBUILD_EXE", IOSPackageDefaults.XCODEBUILD_EXE))
    try:
        _ensure_xcode_ready(xcodebuild_exe)
    except RuntimeError as error:
        print(f"[run_package_ios] {error}", file=sys.stderr)
        _report("失败：Xcode 命令行不可用，请检查许可和 SDK")
        return 1

    is_debug_enabled = _is_enabled("BUILD_DEBUG", "true")
    debug_value = "true" if is_debug_enabled else "false"
    build_mode = "debug" if is_debug_enabled else "release"
    signing_mode = os.environ.get(
        "IOS_SIGNING_MODE", IOSPackageDefaults.SIGNING_MODE
    ).strip().lower()
    is_signing_mode_valid = signing_mode in ("unsigned", "signed")
    if not is_signing_mode_valid:
        print(f"[run_package_ios] 不支持的 IOS_SIGNING_MODE：{signing_mode}", file=sys.stderr)
        _report("失败：IOS_SIGNING_MODE 只支持 unsigned 或 signed")
        return 1

    unity_exe = Path(os.environ.get("UNITY_EXE", IOSPackageDefaults.MAC_UNITY_EXE))
    ditto_exe = Path(os.environ.get("DITTO_EXE", IOSPackageDefaults.DITTO_EXE))
    timestamp = datetime.now().strftime("%Y_%m_%d_%H%M%S")
    out_dir = work_root / OUT_RELATIVE / timestamp
    project_dir = out_dir / "project"
    ipa_dir = out_dir / "ipa"
    config_path = root / CONFIG_RELATIVE
    log_dir = work_root / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    log_name = build_number if build_number else "local"
    unity_log_path = log_dir / (log_name + LOG_SUFFIX)
    xcode_log_path = log_dir / (log_name + "_xcode.log")
    build_version = "0.0." + build_number if build_number.isdigit() else ""
    configuration = os.environ.get(
        "IOS_XCODE_CONFIGURATION", "Debug" if is_debug_enabled else "Release"
    ).strip()
    allow_empty_baseline_for_debug = _is_enabled(EMPTY_BASELINE_ENV, "false")

    try:
        xcode_max_versions = _read_positive_int_env(
            "IOS_XCODE_MAX_VERSIONS", IOSPackageDefaults.XCODE_MAX_VERSIONS
        )
        resource_commit, resource_version, primary_entry_url = _read_package_hotupdate_inputs(
            is_debug_enabled, allow_empty_baseline_for_debug
        )
        entry_urls = _select_entry_urls_for_build(
            primary_entry_url, _read_fallback_entry_urls(), is_debug_enabled
        )
        entry_url = entry_urls[0]
        runtime_fallback_entry_urls = entry_urls[1:]
        print(
            "[run_package_ios] 固定资源提交={0}，资源版本={1}，入口候选={2}，空基线测试={3}".format(
                resource_commit,
                resource_version,
                " -> ".join(entry_urls),
                allow_empty_baseline_for_debug,
            ),
            flush=True,
        )
        git_command = ["git", *github_git_config_args()]
        if os.name == "nt":
            git_command.extend(["-c", "url.https://github.com/.insteadOf=git@github.com:"])
        git_command.extend(
            ["submodule", "update", "--init", "--force", "--recursive", *TEMPLATE_SUBMODULES]
        )
        _run(git_command, root)
        _sync_resources(root, work_root, resource_commit)
        _write_hotupdate_runtime_inputs(
            root,
            resource_version,
            entry_url,
            allow_empty_baseline_for_debug,
            runtime_fallback_entry_urls,
        )

        out_dir.mkdir(parents=True, exist_ok=True)
        removed_xcode_exports = _prune_xcode_exports(
            work_root / OUT_RELATIVE,
            xcode_max_versions,
            timestamp,
        )
        if removed_xcode_exports:
            removed_names = "、".join(item.name for item in removed_xcode_exports)
            print("[run_package_ios] 已清理旧 Xcode 导出：" + removed_names, flush=True)

        if project_dir.exists():
            print("[run_package_ios] 清理上次导出的 Xcode 工程 " + str(project_dir), flush=True)
            shutil.rmtree(project_dir, ignore_errors=True)

        unity_command = [
            str(unity_exe),
            "-batchmode",
            "-quit",
            "-projectPath",
            str(root / PROJECT_RELATIVE),
            "-buildTarget",
            "iOS",
            "-executeMethod",
            UNITY_EXECUTE_METHOD,
            "-logFile",
            str(unity_log_path),
            "-BUILD_OUTPUT",
            str(project_dir),
            "-BUILD_CONFIG",
            str(config_path),
            "-BUILD_DEBUG",
            debug_value,
        ]
        if build_version:
            unity_command.extend(["-BUILD_VERSION", build_version])
        with debug_define_response_file(root / PROJECT_RELATIVE, is_debug_enabled):
            _run(unity_command, root)

        xcodeproj = _find_xcodeproj(project_dir)
        bundle_build_version = build_number if build_number.isdigit() else timestamp.replace("_", "")
        _configure_ios_hotupdate_network(project_dir, is_debug_enabled)
        _apply_ios_launch_screen_background(project_dir, bundle_build_version)
        is_project_only = _is_enabled("IOS_EXPORT_PROJECT_ONLY", "false")
        if is_project_only:
            archive_base = work_root / OUT_RELATIVE / f"game_{timestamp}_xcode"
            archive_path = Path(shutil.make_archive(str(archive_base), "zip", project_dir))
            _stage_jenkins_artifact(artifact_staging_dir, archive_path)
            print(f"[run_package_ios] Xcode 工程已归档：{archive_path}", flush=True)
            _report("成功：iOS Xcode 工程导出")
            return 0

        if signing_mode == "signed":
            exported_ipa = _build_signed_ipa(
                xcodeproj,
                project_dir,
                out_dir,
                ipa_dir,
                configuration,
                xcodebuild_exe,
                xcode_log_path,
                config_path,
            )
            ipa_name, variant = _build_ipa_name(timestamp, build_mode, signing_mode)
            ipa_path = ipa_dir / ipa_name
            if exported_ipa != ipa_path:
                exported_ipa.replace(ipa_path)
        else:
            ipa_name, variant = _build_ipa_name(timestamp, build_mode, signing_mode)
            ipa_path = ipa_dir / ipa_name
            _build_unsigned_ipa(
                xcodeproj,
                project_dir,
                out_dir,
                ipa_path,
                configuration,
                xcodebuild_exe,
                ditto_exe,
                xcode_log_path,
            )

        _stage_jenkins_artifact(artifact_staging_dir, ipa_path)
        _publish_artifact(root, ipa_path, timestamp, build_number, variant)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"[run_package_ios] 失败：{error}", file=sys.stderr)
        _print_log_tail(unity_log_path)
        _print_log_tail(xcode_log_path)
        _report("失败：iOS 打包，原因见控制台")
        return 1

    ipa_size = ipa_path.stat().st_size
    print(f"[run_package_ios] IPA 输出：{ipa_path}，大小 {ipa_size} 字节", flush=True)
    _report("成功：iOS 打包")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
