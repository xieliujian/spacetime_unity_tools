"""Jenkins 微信小游戏打包入口：固定资源构建、转换、校验、归档并上传开发版。

脚本接收 package_release.py 注入的 RESOURCE_COMMIT、RESOURCE_VERSION 与
HOTUPDATE_ENTRY_URL，校验固定 BuildRes 提交后生成 Resources 内的微信热更输入，
调用 Unity 转换 SDK 导出 minigame，执行包体校验，再按 UPLOAD_WECHAT 决定是否使用
miniprogram-ci 上传微信开发版。上传密钥只从受限文件读取，不写入仓库或日志。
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
from typing import Any, cast
from urllib.parse import urlsplit

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))
from platform_config import github_git_config_args, load_platform, remote_url_for_host  # noqa: E402
from package.csc_rsp import debug_define_response_file  # noqa: E402
from resource_hotupdate.package_inputs import (  # noqa: E402
    validate_entry_url,
    write_hotupdate_runtime_inputs,
)

TEMPLATE_SUBMODULES = (
    "client/spacetime_unity_tools",
    "client/spacetime_unity_packages",
)
UNITY_EXECUTE_METHOD = "ST.Core.PlayerBuilder.BuildWeChat"
DEFAULT_MAC_UNITY_EXE = "/Applications/Unity/Hub/Editor/2022.3.35f1/Unity.app/Contents/MacOS/Unity"
DEFAULT_WIN_UNITY_EXE = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
PROJECT_RELATIVE = "client/project"
STREAMING_RELATIVE = "client/project/Assets/StreamingAssets"
HOTUPDATE_RESOURCE_RELATIVE = "client/project/Assets/Resources/Internal/Launch/HotUpdate"
HOTUPDATE_RESOURCE_META_RELATIVE = "client/project/Assets/Resources/Internal/Launch/HotUpdate.meta"
SDK_OUTPUT_RELATIVE = "client/project/Builds/WeChatPkg"
OUTPUT_RELATIVE = "out/wechat"
MINIGAME_RELATIVE = "out/wechat/minigame"
PKG_INFO_RELATIVE = "out/wechat/pkg_info.json"
CONFIG_RELATIVE = "client/project/BuildConfig.json"
LOG_SUFFIX = "_wechat.log"
LOG_TAIL_LINES = 60
TRUE_VALUES = {"1", "true", "yes", "on"}
RESOURCE_COMMIT_PATTERN = re.compile(r"^[0-9a-fA-F]{40}$")
APPID_PATTERN = re.compile(r"^wx[0-9a-fA-F]{16}$")
CODE_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
INT32_MAX = 2**31 - 1
MAIN_PACKAGE_LIMIT = 4 * 1024 * 1024
TOTAL_PACKAGE_LIMIT = 30 * 1024 * 1024
DEFAULT_RESOURCE_REPO = "https://github.com/xieliujian/spacetime_game_template_res_wechat.git"
DEFAULT_RESOURCE_DIR = "BuildRes_wechat"
DEFAULT_APPID = "wx80c263e85f4203e4"
DEFAULT_CODE_VERSION = "0.0.1"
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
FORBIDDEN_SUFFIXES = (".bank", ".key", ".pem", ".p12", ".mobileprovision")


def _find_template_root(start: Path) -> Path | None:
    """向上查找同时包含配表与工具子模块的模板仓库根目录。"""
    for candidate in (start, *start.parents):
        has_table = (candidate / "design" / "table").is_dir()
        has_tools = (candidate / "client" / "spacetime_unity_tools").is_dir()
        if has_table and has_tools:
            return candidate
    return None


def _report(text: str) -> None:
    """输出 Jenkins description-setter 可捕获的单行结果。"""
    print("[结果] " + text, flush=True)


def _run(command: list[str], cwd: Path, extra_env: dict[str, str] | None = None) -> None:
    """执行命令并回显可公开的命令行。"""
    print("[run_package_wechat] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True, env=extra_env)


def _run_unity_export(
    unity_command: list[str],
    work_root: Path,
    project_dir: Path,
    debug_enabled: bool,
) -> None:
    """按 Debug/Release 临时配置 DEBUG_MODE 后执行 Unity 导出。"""
    with debug_define_response_file(project_dir, debug_enabled):
        _run(unity_command, work_root)


def _print_log_tail(log_path: Path) -> None:
    """打印 Unity 日志尾部，便于 Jenkins 控制台定位导出错误。"""
    if not log_path.is_file():
        return
    content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    start_index = max(0, len(content) - LOG_TAIL_LINES)
    for line in content[start_index:]:
        print(line, flush=True)


def _read_bool(name: str, default_value: bool) -> bool:
    """读取布尔环境变量；未设置时返回默认值。"""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default_value
    return raw in TRUE_VALUES


def _read_package_hotupdate_inputs() -> tuple[str, int, str, tuple[str, ...]]:
    """读取并校验固定资源提交、版本、公网 HTTPS 入口和备用入口。"""
    commit = os.environ.get("RESOURCE_COMMIT", "").strip()
    if RESOURCE_COMMIT_PATTERN.fullmatch(commit) is None:
        raise RuntimeError("RESOURCE_COMMIT 必须是完整 40 位 Git 提交 SHA")

    version_text = os.environ.get("RESOURCE_VERSION", "").strip()
    try:
        package_version = int(version_text)
    except ValueError as error:
        raise RuntimeError("RESOURCE_VERSION 必须是正整数") from error
    if (
        package_version < 1
        or package_version > INT32_MAX
        or str(package_version) != version_text
    ):
        raise RuntimeError("RESOURCE_VERSION 必须是正整数")

    entry_url = os.environ.get("HOTUPDATE_ENTRY_URL", "").strip()
    if not entry_url:
        raise RuntimeError("HOTUPDATE_ENTRY_URL 不能为空")
    try:
        validate_entry_url(entry_url)
    except ValueError as error:
        raise RuntimeError(f"HOTUPDATE_ENTRY_URL 非法: {error}") from error
    if urlsplit(entry_url).scheme.lower() != "https":
        raise RuntimeError("微信小游戏 HOTUPDATE_ENTRY_URL 必须使用 HTTPS")

    fallback_values: list[str] = []
    raw_fallback = os.environ.get("HOTUPDATE_FALLBACK_ENTRY_URLS", "").strip()
    for line in raw_fallback.splitlines():
        value = line.strip()
        if not value:
            continue
        try:
            validate_entry_url(value)
        except ValueError as error:
            raise RuntimeError(f"HOTUPDATE_FALLBACK_ENTRY_URLS 非法: {error}") from error
        if urlsplit(value).scheme.lower() != "https":
            raise RuntimeError("微信小游戏备用资源入口必须使用 HTTPS")
        if value != entry_url and value not in fallback_values:
            fallback_values.append(value)
    return commit.lower(), package_version, entry_url, tuple(fallback_values)


def _read_appid(settings: dict[str, str]) -> str:
    """从环境变量或平台配置读取微信 AppID。"""
    raw = os.environ.get("WECHAT_APPID", "").strip() or settings.get("appid", "").strip()
    if not raw:
        raw = DEFAULT_APPID
    if APPID_PATTERN.fullmatch(raw) is None:
        raise RuntimeError("WECHAT_APPID 格式非法，应为 wx 开头 18 位 AppID")
    return raw


def _read_code_version(root: Path, build_number: str) -> str:
    """确定上传开发版和 PlayerSettings 使用的三段版本号。"""
    explicit = os.environ.get("WECHAT_CODE_VERSION", "").strip()
    if explicit:
        version = explicit
    elif build_number.isdigit():
        version = "0.0." + build_number
    else:
        config_path = root / CONFIG_RELATIVE
        version = DEFAULT_CODE_VERSION
        if config_path.is_file():
            try:
                config_data = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                config_data = {}
            if isinstance(config_data, dict):
                configured = config_data.get("bundleVersion")
                if isinstance(configured, str) and configured.strip():
                    version = configured.strip()
    if CODE_VERSION_PATTERN.fullmatch(version) is None:
        raise RuntimeError("微信代码版本必须是 x.y.z 三段数字，例如 0.0.53")
    return version


def _clear_directory(directory: Path) -> None:
    """清空目录内容但保留目录本身。"""
    if not directory.is_dir():
        return
    for item in directory.iterdir():
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()


def _remove_path(path: Path) -> None:
    """删除文件、符号链接或目录。"""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _run_git_output(arguments: list[str], cwd: Path) -> str:
    """执行只读 Git 查询并返回去除首尾空白的输出。"""
    completed = subprocess.run(
        arguments,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _extract_git_archive(archive_path: Path, export_dir: Path) -> None:
    """把固定资源提交的 tar 归档安全解包到临时目录并拒绝链接。"""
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


def _verify_resource_commit(root: Path, work_root: Path, resource_commit: str) -> int:
    """拉取并导出固定 BuildRes 提交，确认微信包引用的资源快照存在且无链接。"""
    settings = load_platform("webgl") or {}
    resource_repo = remote_url_for_host(
        settings.get("resource_repo", DEFAULT_RESOURCE_REPO)
    )
    resource_dir_name = settings.get("resource_dir", DEFAULT_RESOURCE_DIR)
    resource_dir = work_root / resource_dir_name
    git_base = ["git", *github_git_config_args()]
    if (resource_dir / ".git").exists():
        _run(
            [*git_base, "-C", str(resource_dir), "fetch", "origin", "main"],
            resource_dir,
        )
    else:
        _run(
            [*git_base, "clone", "--branch", "main", resource_repo, str(resource_dir)],
            work_root,
        )
    _run(
        [*git_base, "-C", str(resource_dir), "checkout", "--force", resource_commit],
        resource_dir,
    )
    _run([*git_base, "-C", str(resource_dir), "clean", "-fd"], resource_dir)
    materialized = _run_git_output(
        [*git_base, "-C", str(resource_dir), "rev-parse", "HEAD"],
        resource_dir,
    )
    if materialized.lower() != resource_commit.lower():
        raise RuntimeError(
            f"微信资源提交校验失败: {materialized} != {resource_commit}"
        )

    with tempfile.TemporaryDirectory(
        prefix=resource_dir_name + ".export-", dir=work_root
    ) as temp_root:
        export_root = Path(temp_root)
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
        file_count = 0
        total_bytes = 0
        for path in export_dir.rglob("*"):
            if not path.is_file():
                continue
            if any(part in PACKAGE_EXCLUDED_NAMES for part in path.relative_to(export_dir).parts):
                continue
            file_count += 1
            total_bytes += path.stat().st_size
    if file_count == 0:
        raise RuntimeError("固定微信资源提交没有可发布的资源文件")
    print(
        f"[run_package_wechat] 固定 BuildRes 提交={resource_commit}，"
        f"文件数={file_count}，总大小={total_bytes} 字节；微信包不内置物理资源，首启从 COS 全量下载",
        flush=True,
    )
    return file_count


def _write_wechat_runtime_inputs(
    root: Path,
    package_version: int,
    entry_url: str,
    fallback_entry_urls: tuple[str, ...],
) -> Path:
    """在 Unity Resources 下生成微信热更配置与零字节包内资源清单。"""
    streaming_dir = root / STREAMING_RELATIVE
    _clear_directory(streaming_dir)
    resources_dir = root / HOTUPDATE_RESOURCE_RELATIVE
    resources_meta = root / HOTUPDATE_RESOURCE_META_RELATIVE
    _remove_path(resources_dir)
    _remove_path(resources_meta)
    resources_dir.mkdir(parents=True, exist_ok=True)
    write_hotupdate_runtime_inputs(
        resources_dir,
        package_version,
        entry_url,
        fallback_entry_urls=fallback_entry_urls,
        allow_empty_internal_file_list=True,
    )
    print(
        "[run_package_wechat] 已生成 Resources 热更输入：packageVersion="
        f"{package_version}，入口={entry_url}，包内清单=0 字节",
        flush=True,
    )
    return resources_dir


def _should_ignore_package_file(relative: PurePosixPath) -> bool:
    """判断转换产物是否被 project.config.json 的 packOptions 忽略。"""
    text = relative.as_posix()
    return text.endswith(".symbols.unityweb") or text.endswith(".symbols.unityweb.br")


def validate_wechat_package(minigame_dir: Path, expected_appid: str) -> dict[str, object]:
    """校验小游戏必需文件、AppID、禁止文件与主包/总包大小。"""
    required_files = (
        "game.js",
        "game.json",
        "project.config.json",
        "wx-game-kit/config.json",
    )
    for relative in required_files:
        file_path = minigame_dir / relative
        if not file_path.is_file():
            raise RuntimeError("微信小游戏产物缺少必要文件：" + relative)

    try:
        project_config = json.loads(
            (minigame_dir / "project.config.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise RuntimeError("project.config.json 解析失败") from error
    if not isinstance(project_config, dict):
        raise RuntimeError("project.config.json 顶层必须是对象")
    if project_config.get("compileType") != "game":
        raise RuntimeError("project.config.json compileType 必须为 game")
    if str(project_config.get("appid", "")).lower() != expected_appid.lower():
        raise RuntimeError("project.config.json AppID 与本次构建不一致")

    try:
        game_config = json.loads((minigame_dir / "game.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError("game.json 解析失败") from error
    if not isinstance(game_config, dict):
        raise RuntimeError("game.json 顶层必须是对象")
    subpackage_roots: list[str] = []
    raw_subpackages = game_config.get("subpackages", [])
    if isinstance(raw_subpackages, list):
        for item in raw_subpackages:
            if isinstance(item, dict):
                root_value = item.get("root")
                if isinstance(root_value, str) and root_value.strip():
                    subpackage_roots.append(root_value.strip("/"))

    main_bytes = 0
    total_bytes = 0
    file_count = 0
    for path in sorted(minigame_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = PurePosixPath(path.relative_to(minigame_dir).as_posix())
        if _should_ignore_package_file(relative):
            continue
        lower_name = path.name.lower()
        if lower_name.endswith(FORBIDDEN_SUFFIXES):
            raise RuntimeError("微信小游戏代码包包含禁止文件：" + relative.as_posix())
        size = path.stat().st_size
        is_subpackage = any(
            relative.as_posix() == root or relative.as_posix().startswith(root + "/")
            for root in subpackage_roots
        )
        if not is_subpackage:
            main_bytes += size
        total_bytes += size
        file_count += 1

    if main_bytes > MAIN_PACKAGE_LIMIT:
        raise RuntimeError(
            f"微信小游戏主包超过 4 MiB：{main_bytes} 字节"
        )
    if total_bytes > TOTAL_PACKAGE_LIMIT:
        raise RuntimeError(
            f"微信小游戏代码包总大小超过 30 MiB：{total_bytes} 字节"
        )
    return {
        "file_count": file_count,
        "main_package_bytes": main_bytes,
        "total_package_bytes": total_bytes,
        "main_package_limit_bytes": MAIN_PACKAGE_LIMIT,
        "total_package_limit_bytes": TOTAL_PACKAGE_LIMIT,
        "subpackages": subpackage_roots,
    }


def _resolve_upload_key_path() -> Path:
    """定位 Jenkins 受限目录中的微信代码上传私钥。"""
    configured = os.environ.get("WECHAT_UPLOAD_PRIVATE_KEY_PATH", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / "jenkins" / "wechat-upload.key").resolve()


def _resolve_node_executable() -> Path:
    """定位 miniprogram-ci 使用的 Node 可执行文件。"""
    configured = os.environ.get("NODE_EXE", "").strip()
    if configured:
        return Path(configured)
    from_path = shutil.which("node")
    if from_path:
        return Path(from_path)
    jenkins_node = Path.home() / "jenkins" / "bin" / "node"
    if jenkins_node.is_file():
        return jenkins_node
    raise RuntimeError("找不到 Node.js，请设置 NODE_EXE 或把 node 加入 Jenkins PATH")


def _resolve_ci_module() -> Path:
    """定位持久安装的 miniprogram-ci 模块。"""
    configured = os.environ.get("MINIPROGRAM_CI_MODULE", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / "jenkins" / "wechat-ci" / "node_modules" / "miniprogram-ci").resolve()


def _upload_wechat_dev_version(
    minigame_dir: Path,
    appid: str,
    code_version: str,
    desc: str,
) -> None:
    """调用 miniprogram-ci 上传微信开发版；密钥不进入命令行或日志。"""
    key_path = _resolve_upload_key_path()
    if not key_path.is_file():
        raise RuntimeError(
            "未找到微信代码上传密钥，请配置 WECHAT_UPLOAD_PRIVATE_KEY_PATH 或 "
            + str(key_path)
        )
    node_exe = _resolve_node_executable()
    ci_module = _resolve_ci_module()
    if not ci_module.is_dir():
        raise RuntimeError(
            "未找到 miniprogram-ci，请先安装到 " + str(ci_module.parent.parent)
        )
    upload_script = MODULE_DIR / "wechat_ci_upload.cjs"
    environment = dict(os.environ)
    environment["WECHAT_APPID"] = appid
    environment["WECHAT_PROJECT_PATH"] = str(minigame_dir)
    environment["WECHAT_UPLOAD_PRIVATE_KEY_PATH"] = str(key_path)
    environment["WECHAT_CODE_VERSION"] = code_version
    environment["WECHAT_CODE_DESC"] = desc
    environment["MINIPROGRAM_CI_MODULE"] = str(ci_module)
    print(
        "[run_package_wechat] 开始上传微信开发版，AppID="
        f"{appid}，版本={code_version}，Robot={environment.get('WECHAT_UPLOAD_ROBOT', '1')}",
        flush=True,
    )
    _run([str(node_exe), str(upload_script)], minigame_dir, environment)


def _write_pkg_info(path: Path, info: dict[str, object]) -> None:
    """原子写入本次产物元数据，便于 Jenkins 归档与后续上传追溯。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _default_unity_exe() -> str:
    """按当前系统返回 Unity 2022.3.35f1 默认路径。"""
    if sys.platform == "darwin":
        return DEFAULT_MAC_UNITY_EXE
    return DEFAULT_WIN_UNITY_EXE


def main() -> int:
    """构建微信小游戏、校验归档，并按 UPLOAD_WECHAT 上传开发版。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_package_wechat] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1
    if not _read_bool("BUILD_WECHAT", True):
        _report("失败：未勾选 BUILD_WECHAT")
        return 1

    debug_enabled = _read_bool("BUILD_DEBUG", True)
    upload_enabled = _read_bool("UPLOAD_WECHAT", True)
    debug_value = "true" if debug_enabled else "false"
    settings = load_platform("webgl") or {}
    work_root = root.parent
    project_dir = root / PROJECT_RELATIVE
    sdk_output = root / SDK_OUTPUT_RELATIVE
    minigame_output = work_root / MINIGAME_RELATIVE
    pkg_info_path = work_root / PKG_INFO_RELATIVE
    log_dir = work_root / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    log_name = build_number if build_number else "local"
    log_path = log_dir / (log_name + LOG_SUFFIX)
    info: dict[str, object] = {}

    try:
        _remove_path(minigame_output)
        _remove_path(pkg_info_path)
        resource_commit, package_version, entry_url, fallback_urls = (
            _read_package_hotupdate_inputs()
        )
        appid = _read_appid(settings)
        code_version = _read_code_version(root, build_number)
        unity_exe = Path(os.environ.get("UNITY_EXE", _default_unity_exe()))
        if not unity_exe.is_file():
            raise RuntimeError("找不到 Unity Editor：" + str(unity_exe))

        print(
            "[run_package_wechat] 固定资源版本=r{0}，BuildRes={1}，入口={2}，"
            "代码版本={3}，Debug={4}".format(
                package_version,
                resource_commit,
                entry_url,
                code_version,
                debug_value,
            ),
            flush=True,
        )
        git_command = ["git", *github_git_config_args()]
        if os.name == "nt":
            git_command.extend(
                ["-c", "url.https://github.com/.insteadOf=git@github.com:"]
            )
        git_command.extend(
            ["submodule", "update", "--init", "--force", "--recursive", *TEMPLATE_SUBMODULES]
        )
        _run(git_command, root)

        resource_file_count = _verify_resource_commit(root, work_root, resource_commit)
        _write_wechat_runtime_inputs(
            root,
            package_version,
            entry_url,
            fallback_urls,
        )

        if sdk_output.exists():
            _remove_path(sdk_output)
        unity_command = [
            str(unity_exe),
            "-batchmode",
            "-quit",
            "-projectPath",
            str(project_dir),
            "-buildTarget",
            "WebGL",
            "-executeMethod",
            UNITY_EXECUTE_METHOD,
            "-logFile",
            str(log_path),
            "-WECHAT_APPID",
            appid,
            "-BUILD_VERSION",
            code_version,
            "-BUILD_DEBUG",
            debug_value,
        ]
        # 与 Windows、Android、iOS 一致：仅 Debug 导出临时定义 DEBUG_MODE，
        # Release 导出前移除已有定义，结束后恢复原始 csc.rsp。
        _run_unity_export(unity_command, root, project_dir, debug_enabled)

        converted_minigame = sdk_output / "minigame"
        if not converted_minigame.is_dir():
            raise RuntimeError("Unity 导出成功但未生成 Builds/WeChatPkg/minigame")
        _remove_path(minigame_output)
        minigame_output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(converted_minigame, minigame_output)
        package_report = validate_wechat_package(minigame_output, appid)
        info = {
            "appid": appid,
            "build_number": build_number,
            "code_version": code_version,
            "debug": debug_enabled,
            "entry_url": entry_url,
            "fallback_entry_urls": list(fallback_urls),
            "resource_commit": resource_commit,
            "resource_version": package_version,
            "resource_repo_file_count": resource_file_count,
            "minigame_relative": "minigame",
            "package": package_report,
            "upload_requested": upload_enabled,
            "upload_status": "pending" if upload_enabled else "skipped",
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        _write_pkg_info(pkg_info_path, info)
        print(
            "[run_package_wechat] 小游戏校验通过：文件={0}，主包={1} 字节，"
            "总包={2} 字节".format(
                package_report["file_count"],
                package_report["main_package_bytes"],
                package_report["total_package_bytes"],
            ),
            flush=True,
        )
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"[run_package_wechat] 失败：{error}", file=sys.stderr)
        _print_log_tail(log_path)
        if info:
            info["upload_status"] = "not_run"
            _write_pkg_info(pkg_info_path, info)
        _report("失败：微信小游戏打包，原因见控制台")
        return 1
    finally:
        _remove_path(root / HOTUPDATE_RESOURCE_RELATIVE)
        _remove_path(root / HOTUPDATE_RESOURCE_META_RELATIVE)
        _remove_path(sdk_output)
        builds_dir = project_dir / "Builds"
        if builds_dir.is_dir() and not any(builds_dir.iterdir()):
            builds_dir.rmdir()
            _remove_path(project_dir / "Builds.meta")

    if upload_enabled:
        job_name = os.environ.get("JOB_NAME", "local")
        desc = os.environ.get("WECHAT_CODE_DESC", "").strip()
        if not desc:
            desc = f"Jenkins {job_name}#{build_number or '0'} r{package_version}"
        try:
            _upload_wechat_dev_version(minigame_output, appid, code_version, desc)
            info["upload_status"] = "uploaded"
            print("[run_package_wechat] 微信开发版上传成功。", flush=True)
        except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
            print(f"[run_package_wechat] 上传开发版失败：{error}", file=sys.stderr)
            info["upload_status"] = "failed"
            info["upload_error"] = str(error)
            _write_pkg_info(pkg_info_path, info)
            _report("失败：微信小游戏包已生成，但上传微信开发版失败")
            return 1
    else:
        print("[run_package_wechat] UPLOAD_WECHAT=false，仅构建归档，不上传微信平台。", flush=True)

    _write_pkg_info(pkg_info_path, info)
    if upload_enabled:
        _report(
            f"成功：微信小游戏打包并上传开发版 v{code_version}，资源 r{package_version}"
        )
    else:
        _report(
            f"成功：微信小游戏打包归档 v{code_version}，资源 r{package_version}（未上传）"
        )
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        configurable_stream = cast(Any, _stream)
        if hasattr(_stream, "reconfigure"):
            configurable_stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
