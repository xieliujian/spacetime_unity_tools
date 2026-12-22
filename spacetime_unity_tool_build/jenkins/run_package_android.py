"""Jenkins Android 独立包入口：导出 Unity Gradle 工程，再用 gradle 生成 APK。

用法：
    python run_package_android.py

流程与参考工程一致：Unity 只负责导出 Gradle 工程，APK 由 gradlew assembleRelease 产出，
最终拷贝到工作区 out/android/game.apk，由 Jenkins 归档，不提交到任何 Git 仓库。
SDK 渠道由 SDK_CHANNEL 或 BuildConfig.json 的 sdkChannel 指定，缺省为 SDKBase，导出后注入 AAR/Manifest。
签名相关环境变量由 Jenkins 凭据注入，Unity 侧直接读取，四项都提供时才启用自定义签名：
    ANDROID_KEYSTORE_PATH、ANDROID_KEYSTORE_PASS、ANDROID_KEYALIAS_NAME、ANDROID_KEYALIAS_PASS
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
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
UNITY_EXECUTE_METHOD = "ST.Core.PlayerBuilder.BuildAndroid"
DEFAULT_UNITY_EXE = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
DEFAULT_MAC_UNITY_EXE = "/Applications/Unity/Hub/Editor/2022.3.35f1/Unity.app/Contents/MacOS/Unity"
DEFAULT_GRADLE_EXE = "D:/gradle-7.6.6/bin/gradle.bat"
DEFAULT_JAVA_HOME = "C:/Program Files/Java/jdk-15"
PROJECT_RELATIVE = "out/android/project"
APK_DIR_RELATIVE = "out/android"
CONFIG_RELATIVE = "client/project/BuildConfig.json"
GRADLE_TASK = "assembleRelease"
APK_NAME_PREFIX = "launcher-release"
LOG_SUFFIX = "_android.log"
LOG_TAIL_LINES = 40
TRUE_VALUES = {"1", "true", "yes", "on"}
BUILD_TARGET = "Android"
DEFAULT_ARCH = "ARM64"
RESOURCE_REPO = "https://github.com/xieliujian/spacetime_game_template_res_android.git"
RESOURCE_DIR_NAME = "BuildRes_android"
STREAMING_RELATIVE = "client/project/Assets/StreamingAssets"
SDK_RELATIVE = "client/project/SDK"
DEFAULT_SDK_CHANNEL = "SDKBase"
DOWNLOAD_PUBLISHER = MODULE_DIR / "download" / "publish.rb"
DEFAULT_DOWNLOAD_ROOT = "/Users/xieliujian/package-downloads"
DEFAULT_DOWNLOAD_MAX_VERSIONS = "10"
GRADLE_MIRROR_MARKER = "// SP_GRADLE_MIRROR"
GRADLE_MIRROR_PLUGIN = "https://maven.aliyun.com/repository/gradle-plugin"
GRADLE_MIRROR_GOOGLE = "https://maven.aliyun.com/repository/google"
GRADLE_MIRROR_PUBLIC = "https://maven.aliyun.com/repository/public"
RESOURCE_COMMIT_PATTERN = re.compile(r"^[0-9a-fA-F]{40}$")
RESOURCE_VERSION_ENV = "RESOURCE_VERSION"
RESOURCE_COMMIT_ENV = "RESOURCE_COMMIT"
HOTUPDATE_ENTRY_URL_ENV = "HOTUPDATE_ENTRY_URL"
HOTUPDATE_FALLBACK_ENTRY_URLS_ENV = "HOTUPDATE_FALLBACK_ENTRY_URLS"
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


def _run(command: list[str], cwd: Path, extra_env: dict[str, str] | None = None) -> None:
    """执行命令，失败时抛出异常。"""
    print("[run_package_android] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True, env=extra_env)


def _print_log_tail(log_path: Path) -> None:
    """打印 Unity 日志尾部，便于 Jenkins 控制台定位失败原因。"""
    is_log_exists = log_path.is_file()
    if not is_log_exists:
        return

    content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    start_index = max(0, len(content) - LOG_TAIL_LINES)
    for line in content[start_index:]:
        print(line, flush=True)


def _resolve_android_java_home(unity_exe: Path) -> str:
    """按 Unity OpenJDK、默认 JDK、环境变量 JAVA_HOME 的顺序定位 gradle 用的 JDK。"""
    editor_root = unity_exe.parent
    is_mac_editor = editor_root.name == "MacOS"
    if is_mac_editor:
        editor_root = editor_root.parent
    java_home_candidates = [
        editor_root / "PlaybackEngines" / "AndroidPlayer" / "OpenJDK",
        editor_root / "Data" / "PlaybackEngines" / "AndroidPlayer" / "OpenJDK",
    ]
    if len(unity_exe.parents) > 3:
        java_home_candidates.append(
            unity_exe.parents[3] / "PlaybackEngines" / "AndroidPlayer" / "OpenJDK"
        )
    for java_home in java_home_candidates:
        if java_home.is_dir():
            return str(java_home)

    # Gradle 7.6 不支持 Java 21，Jenkins 环境里的 JAVA_HOME 不能直接沿用
    default_java = Path(DEFAULT_JAVA_HOME)
    is_default_java_exists = default_java.is_dir()
    if is_default_java_exists:
        default_java_text = str(default_java)
        return default_java_text

    env_java_home = os.environ.get("JAVA_HOME", "").strip()
    return env_java_home


def _resolve_gradle_command(project_dir: Path) -> str:
    """按 gradlew、GRADLE_EXE、默认安装路径、PATH 的顺序解析 gradle 命令。"""
    wrapper_names = ("gradlew.bat", "gradlew") if os.name == "nt" else ("gradlew", "gradlew.bat")
    for wrapper_name in wrapper_names:
        wrapper = project_dir / wrapper_name
        is_wrapper_exists = wrapper.is_file()
        if is_wrapper_exists:
            if wrapper_name == "gradlew" and not os.access(wrapper, os.X_OK):
                wrapper.chmod(wrapper.stat().st_mode | 0o111)
            return str(wrapper)

    gradle_exe = os.environ.get("GRADLE_EXE", "").strip()
    has_env_gradle = bool(gradle_exe)
    if has_env_gradle:
        return gradle_exe

    # Unity 导出工程不带 gradlew，缺省用本机安装的 gradle
    if os.name == "nt":
        default_gradle = Path(DEFAULT_GRADLE_EXE)
        is_default_exists = default_gradle.is_file()
        if is_default_exists:
            return str(default_gradle)

    path_gradle = shutil.which("gradle")
    if path_gradle is None:
        return ""

    return path_gradle


def _find_release_apk(project_dir: Path) -> Path | None:
    """在导出的 Gradle 工程里查找 release APK，优先取 launcher 产物。"""
    apk_paths = sorted(project_dir.glob("**/build/outputs/apk/release/*.apk"))
    selected: Path | None = None
    for apk_path in apk_paths:
        is_launcher_apk = apk_path.name.startswith(APK_NAME_PREFIX)
        if is_launcher_apk:
            selected = apk_path
            break

    is_selected_missing = selected is None
    if is_selected_missing and apk_paths:
        selected = apk_paths[0]

    return selected


def _read_package_hotupdate_inputs() -> tuple[str, int, str]:
    """读取并校验 Android 打包所需的固定资源提交、基线和入口地址。"""
    commit = os.environ.get(RESOURCE_COMMIT_ENV, "").strip()
    is_commit_valid = RESOURCE_COMMIT_PATTERN.fullmatch(commit) is not None
    if not is_commit_valid:
        raise RuntimeError("RESOURCE_COMMIT 必须是完整 40 位 Git 提交 SHA")

    version_text = os.environ.get(RESOURCE_VERSION_ENV, "").strip()
    try:
        package_version = int(version_text)
    except ValueError as error:
        raise RuntimeError("RESOURCE_VERSION 必须是正整数") from error
    is_version_valid = 1 <= package_version <= INT32_MAX
    if not is_version_valid or str(package_version) != version_text:
        raise RuntimeError("RESOURCE_VERSION 必须是正整数")

    entry_url = os.environ.get(HOTUPDATE_ENTRY_URL_ENV, "").strip()
    if not entry_url:
        raise RuntimeError("HOTUPDATE_ENTRY_URL 不能为空")
    try:
        entry_url = validate_entry_url(entry_url)
    except ValueError as error:
        raise RuntimeError("HOTUPDATE_ENTRY_URL 非法: {0}".format(error)) from error
    return commit.lower(), package_version, entry_url


def _run_git_output(arguments: list[str], cwd: Path) -> str:
    """执行只读 Git 查询并返回去掉首尾空白的输出。"""
    completed = subprocess.run(
        arguments,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _validate_entry_url_for_build(entry_url: str, is_debug_enabled: bool) -> None:
    """Release 包只允许 HTTPS，Debug 测试包允许已配置的内网 HTTP。"""
    scheme = urlsplit(entry_url).scheme.lower()
    is_insecure_release = not is_debug_enabled and scheme == "http"
    if is_insecure_release:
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
            raise RuntimeError("HOTUPDATE_FALLBACK_ENTRY_URLS 非法: {0}".format(error)) from error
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
    """从指定提交导出隔离资源树，避免工作副本未跟踪或忽略文件入包。"""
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
    """把指定 BuildRes 提交物化到 StreamingAssets，Unity 会把它打进 APK 的 assets 目录。"""
    platform_settings = load_platform("android") or {}
    resource_repo = remote_url_for_host(platform_settings.get("resource_repo", RESOURCE_REPO))
    resource_dir_name = platform_settings.get("resource_dir", RESOURCE_DIR_NAME)
    resource_dir = work_root / resource_dir_name
    git_base = ["git", *github_git_config_args()]
    is_repo_exists = (resource_dir / ".git").exists()
    if is_repo_exists:
        _run([*git_base, "-C", str(resource_dir), "fetch", "origin", "main"], resource_dir)
    else:
        _run([*git_base, "clone", "--branch", "main", resource_repo, str(resource_dir)], work_root)
    _run([*git_base, "-C", str(resource_dir), "checkout", "--force", resource_commit], resource_dir)
    _run([*git_base, "-C", str(resource_dir), "clean", "-fd"], resource_dir)
    materialized_commit = _run_git_output(
        [*git_base, "-C", str(resource_dir), "rev-parse", "HEAD"],
        resource_dir,
    )
    if materialized_commit.lower() != resource_commit.lower():
        raise RuntimeError(
            "Android 资源提交校验失败: {0} != {1}".format(
                materialized_commit, resource_commit
            )
        )

    streaming_dir = root / STREAMING_RELATIVE
    with tempfile.TemporaryDirectory(prefix=resource_dir_name + ".export-", dir=work_root) as temp_root:
        export_dir = _export_git_commit(
            resource_dir, resource_commit, Path(temp_root), git_base
        )
        streaming_dir.mkdir(parents=True, exist_ok=True)
        _clear_directory(streaming_dir)
        _copy_exported_resources(export_dir, streaming_dir)
    print("[run_package_android] 资源已同步到 " + str(streaming_dir), flush=True)


def _write_hotupdate_runtime_inputs(
    root: Path,
    package_version: int,
    entry_url: str,
    fallback_entry_urls: tuple[str, ...] = (),
) -> None:
    """把热更运行配置和最终包内清单写入 StreamingAssets。"""
    streaming_dir = root / STREAMING_RELATIVE
    write_hotupdate_runtime_inputs(
        streaming_dir,
        package_version,
        entry_url,
        fallback_entry_urls=fallback_entry_urls,
    )
    print(
        "[run_package_android] 已生成 hotupdate.json 与 internal_file_list.txt，基线 {0}".format(
            package_version
        ),
        flush=True,
    )


def _default_unity_exe() -> str:
    """按当前系统选择 Unity 编辑器默认路径，优先使用环境变量覆盖。"""
    if sys.platform == "darwin":
        return DEFAULT_MAC_UNITY_EXE
    return DEFAULT_UNITY_EXE


def _publish_artifact(
    root: Path,
    apk_path: Path,
    timestamp: str,
    build_number: str,
) -> None:
    """把本次 APK 发布到本机下载站，文件名和版本目录均带时间戳。"""
    disabled_value = os.environ.get("DOWNLOAD_PUBLISH_DISABLED", "").strip().lower()
    if disabled_value in TRUE_VALUES:
        print("[run_package_android] 已禁用下载站发布", flush=True)
        return

    ruby_exe = os.environ.get("RUBY_EXE", "").strip() or shutil.which("ruby") or "/usr/bin/ruby"
    is_ruby_missing = not Path(ruby_exe).is_file()
    if is_ruby_missing:
        raise RuntimeError("找不到 Ruby，无法发布 APK 到下载站: " + ruby_exe)
    download_root = os.environ.get("DOWNLOAD_ROOT", DEFAULT_DOWNLOAD_ROOT).strip()
    max_versions = os.environ.get("DOWNLOAD_MAX_VERSIONS", DEFAULT_DOWNLOAD_MAX_VERSIONS).strip()
    _run(
        [
            ruby_exe,
            str(DOWNLOAD_PUBLISHER),
            "--platform",
            "android",
            "--source",
            str(apk_path),
            "--root",
            download_root,
            "--product",
            "game",
            "--timestamp",
            timestamp,
            "--build-number",
            build_number,
            "--max-versions",
            max_versions,
        ],
        root,
    )


def _configure_gradle_mirrors(project_dir: Path) -> None:
    """在 Unity 导出的临时设置中把阿里云 Maven 镜像插到官方源之前，官方源仍作为回退。"""
    disabled_value = os.environ.get("GRADLE_CN_MIRROR_DISABLED", "").strip().lower()
    forced_value = os.environ.get("GRADLE_CN_MIRROR", "").strip().lower()
    is_disabled = disabled_value in TRUE_VALUES
    is_enabled = forced_value in TRUE_VALUES or (sys.platform == "darwin" and not is_disabled)
    if not is_enabled:
        return

    settings_path = project_dir / "settings.gradle"
    is_settings_missing = not settings_path.is_file()
    if is_settings_missing:
        return
    content = settings_path.read_text(encoding="utf-8")
    has_marker = GRADLE_MIRROR_MARKER in content
    if has_marker:
        return

    def _replace_google(match: re.Match[str]) -> str:
        """在每个 google() 前插入 Google 与公共库的阿里云镜像。"""
        indent = match.group(1)
        lines = [
            indent + GRADLE_MIRROR_MARKER,
            indent + 'maven { url = uri("' + GRADLE_MIRROR_GOOGLE + '") }',
            indent + 'maven { url = uri("' + GRADLE_MIRROR_PUBLIC + '") }',
            indent + "google()",
        ]
        return "\n".join(lines)

    def _replace_plugin_portal(match: re.Match[str]) -> str:
        """在 Gradle 插件门户前插入阿里云插件镜像。"""
        indent = match.group(1)
        lines = [
            indent + 'maven { url = uri("' + GRADLE_MIRROR_PLUGIN + '") }',
            indent + "gradlePluginPortal()",
        ]
        return "\n".join(lines)

    content = re.sub(r"(?m)^(\s*)google\(\)\s*$", _replace_google, content)
    content = re.sub(
        r"(?m)^(\s*)gradlePluginPortal\(\)\s*$", _replace_plugin_portal, content
    )
    settings_path.write_text(content, encoding="utf-8", newline="\n")
    print("[run_package_android] Gradle 已启用阿里云 Maven 镜像", flush=True)


def _read_sdk_channel(config_path: Path) -> str:
    """读取 SDK_CHANNEL、BuildConfig.json 的 sdkChannel，缺省使用 SDKBase。"""
    env_channel = os.environ.get("SDK_CHANNEL", "").strip()
    if env_channel:
        return env_channel
    if not config_path.is_file():
        return DEFAULT_SDK_CHANNEL
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"读取 BuildConfig.json 失败: {error}") from error
    if not isinstance(data, dict):
        raise RuntimeError("BuildConfig.json 根节点必须是对象")
    channel = data.get("sdkChannel", DEFAULT_SDK_CHANNEL)
    if not isinstance(channel, str):
        raise RuntimeError("BuildConfig.json 的 sdkChannel 必须是字符串")
    text = channel.strip()
    if not text:
        return DEFAULT_SDK_CHANNEL
    return text


def _inject_sdk(root: Path, project_dir: Path, config_path: Path) -> None:
    """在 Unity 导出 Gradle 工程后、Gradle 构建前注入渠道 SDK。"""
    channel = _read_sdk_channel(config_path)
    androidproj = root / SDK_RELATIVE / channel / "AndroidProj"
    if not androidproj.is_dir():
        if channel == DEFAULT_SDK_CHANNEL:
            print("[run_package_android] SDKBase 未准备，跳过 SDK 注入", flush=True)
            return
        raise RuntimeError(f"SDK 渠道目录不存在: {androidproj}")
    from sdk.native.inject import GradleInjectionRequest, UnityGradleSdkInjector

    result = UnityGradleSdkInjector().inject(
        GradleInjectionRequest(project_dir, androidproj)
    )
    print(
        "[run_package_android] SDK 注入 {0} 个 AAR，changed={1}".format(
            len(result.copied_aars), result.changed
        ),
        flush=True,
    )


def main() -> int:
    """导出 Gradle 工程、执行 gradle 打包并收集 APK。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_package_android] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    flag_value = os.environ.get("BUILD_ANDROID", "true").strip().lower()
    is_enabled = flag_value in TRUE_VALUES
    if not is_enabled:
        _report("失败：未勾选 BUILD_ANDROID")
        return 1

    debug_flag_value = os.environ.get("BUILD_DEBUG", "true").strip().lower()
    is_debug_enabled = debug_flag_value in TRUE_VALUES
    debug_value = "true"
    if not is_debug_enabled:
        debug_value = "false"

    unity_exe = Path(os.environ.get("UNITY_EXE", _default_unity_exe()))
    timestamp = datetime.now().strftime("%Y_%m_%d_%H%M%S")
    # 产物放在工作区根目录，与 src 同级，方便 Jenkins 归档
    work_root = root.parent
    project_dir = work_root / PROJECT_RELATIVE
    apk_path = work_root / APK_DIR_RELATIVE / f"game_{timestamp}.apk"
    config_path = root / CONFIG_RELATIVE
    log_dir = work_root / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    build_version = ""
    is_build_number_numeric = build_number.isdigit()
    if is_build_number_numeric:
        build_version = "0.0." + build_number
    log_name = build_number if build_number else "local"
    log_path = log_dir / (log_name + LOG_SUFFIX)
    target_arch = os.environ.get("ANDROID_ARCH", DEFAULT_ARCH).strip()

    try:
        resource_commit, package_version, primary_entry_url = _read_package_hotupdate_inputs()
        fallback_entry_urls = _read_fallback_entry_urls()
        entry_urls = _select_entry_urls_for_build(
            primary_entry_url, fallback_entry_urls, is_debug_enabled
        )
        entry_url = entry_urls[0]
        runtime_fallback_entry_urls = entry_urls[1:]
        print(
            "[run_package_android] 固定资源提交={0}，基线={1}，入口候选={2}".format(
                resource_commit, package_version, " -> ".join(entry_urls)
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
            root, package_version, entry_url, runtime_fallback_entry_urls
        )

        if project_dir.exists():
            print("[run_package_android] 清理上次导出的工程 " + str(project_dir), flush=True)
            shutil.rmtree(project_dir, ignore_errors=True)

        unity_command = [
            str(unity_exe),
            "-batchmode",
            "-quit",
            "-projectPath",
            str(root / "client" / "project"),
            "-buildTarget",
            BUILD_TARGET,
            "-executeMethod",
            UNITY_EXECUTE_METHOD,
            "-logFile",
            str(log_path),
            "-BUILD_OUTPUT",
            str(project_dir),
            "-BUILD_CONFIG",
            str(config_path),
            "-BUILD_ARCH",
            target_arch,
            "-BUILD_DEBUG",
            debug_value,
        ]
        if is_build_number_numeric:
            unity_command.extend(["-BUILD_VERSION", build_version])
        project_root = root / "client" / "project"
        with debug_define_response_file(project_root, is_debug_enabled):
            _run(unity_command, root)

        _inject_sdk(root, project_dir, config_path)
        _configure_gradle_mirrors(project_dir)

        gradle_command = _resolve_gradle_command(project_dir)
        is_gradle_missing = not gradle_command
        if is_gradle_missing:
            print("[run_package_android] 找不到 gradle：gradlew.bat、GRADLE_EXE、默认路径与 PATH 都不可用",
                file=sys.stderr)
            _report("失败：找不到 gradle，无法生成 APK")
            return 1

        java_home = _resolve_android_java_home(unity_exe)
        gradle_env = dict(os.environ)
        has_java_home = bool(java_home)
        if has_java_home:
            gradle_env["JAVA_HOME"] = java_home
        print("[run_package_android] gradle={0}，JAVA_HOME={1}".format(gradle_command, java_home), flush=True)
        _run([gradle_command, GRADLE_TASK], project_dir, gradle_env)
    except (subprocess.CalledProcessError, RuntimeError, ValueError) as error:
        print(f"[run_package_android] 失败：{error}", file=sys.stderr)
        _print_log_tail(log_path)
        _report("失败：Android 打包，原因见控制台")
        return 1

    release_apk = _find_release_apk(project_dir)
    is_release_missing = release_apk is None
    if is_release_missing:
        print("[run_package_android] gradle 执行完成但没有找到 release APK", file=sys.stderr)
        _report("失败：gradle 没有生成 APK")
        return 1

    apk_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(release_apk, apk_path)
    apk_size = apk_path.stat().st_size
    print(f"[run_package_android] APK 输出：{apk_path}，大小 {apk_size} 字节", flush=True)
    try:
        _publish_artifact(root, apk_path, timestamp, build_number)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"[run_package_android] 发布下载站失败：{error}", file=sys.stderr)
        _report("失败：Android 包已生成，但发布下载站失败")
        return 1
    _report("成功：Android 打包")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())

