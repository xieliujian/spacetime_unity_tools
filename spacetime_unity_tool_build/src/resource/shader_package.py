"""Shader 打包编排：调用 Unity batchmode 生成 AssetBundle，并提交资源仓库。

Python 负责编排与提交，真正的 AssetBundle 生成由 Unity 编辑器批处理完成。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from resource.git_repo import commit_paths, ensure_repo, push

EXECUTE_METHOD = "ST.Core.Builder.Build"
DEFAULT_UNITY_EXE_WINDOWS = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
DEFAULT_UNITY_EXE_MACOS = "/Applications/Unity/Hub/Editor/2022.3.35f1/Unity.app/Contents/MacOS/Unity"


def default_unity_exe() -> str:
    """按当前宿主系统返回 Unity 编辑器默认路径，支持 Windows 与 macOS 构建节点。"""
    if sys.platform == "darwin":
        return DEFAULT_UNITY_EXE_MACOS
    return DEFAULT_UNITY_EXE_WINDOWS


DEFAULT_UNITY_EXE = default_unity_exe()
PLATFORM_NAMES = {"windows": "standalone", "android": "android", "ios": "ios", "webgl": "webgl"}
DEFAULT_COMMIT_MESSAGE = "[Shader] 更新 Shader 打包产物"
LOG_FILE_SUFFIX = "_other_shader.log"
LOG_KEEP_COUNT = 25
LOG_TAIL_LINES = 40
SHADER_CACHE_PATHS = ("Library/ShaderCache", "Library/ShaderCache.db")
DEFAULT_SHADER_CONTAINER_OUTPUT_ROOT = "Assets/Shaders"  # project 内 ShaderContainer 输出根目录
SHADER_COMMIT_PATHS = ("depend", "builds.txt")
NON_SHADER_DATABASE_PATHS = (
    "assetbundledb_scene.txt",
    "assetbundledb_ui.txt",
    "assetbundledb_other.txt",
    "assetbundledb_character.txt",
    "assetbundledb_particle.txt",
)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


@dataclass(frozen=True, slots=True)
class ShaderPackageResult:
    """一次 Shader 打包的结果摘要。"""

    output_dir: Path
    committed: bool
    pushed: bool


def resolve_platform(value: str) -> str:
    """把命令行平台名转成 Unity 的 BUILD_TARGET_NAME。"""
    key = value.strip().lower()
    if key not in PLATFORM_NAMES:
        raise ValueError(f"不支持的平台: {value}")
    return PLATFORM_NAMES[key]


def resolve_shader_container_output_root(value: str) -> str:
    """校验并规范化 project 内的 ShaderContainer 输出根目录。"""
    normalized_root = value.strip().replace("\\", "/").rstrip("/")
    is_assets_root = normalized_root == "Assets"
    is_assets_child = normalized_root.startswith("Assets/")
    is_under_assets = is_assets_root or is_assets_child
    if not is_under_assets:
        raise ValueError(f"ShaderContainer 输出根目录必须位于 Assets 下: {value}")

    path_parts = normalized_root.split("/")
    has_invalid_part = any(part in ("", ".", "..") for part in path_parts)
    if has_invalid_part:
        raise ValueError(f"ShaderContainer 输出根目录包含非法路径段: {value}")

    return normalized_root


BUNDLE_NAME_PREFIX = "Bundle Name:"
BUNDLE_COMPRESSED_PREFIX = "Compressed Size:"
BUNDLE_UNCOMPRESSED_PREFIX = "Complete build size"
CATEGORY_START_PREFIX = "Uncompressed usage by category"
CATEGORY_PATTERN = re.compile(r"^(.+?)\s+([\d.]+)\s*(kb|mb|b)\s+([\d.]+)%", re.IGNORECASE)
UNIT_TO_KB = {"B": 1.0 / 1024.0, "KB": 1.0, "MB": 1024.0}


@dataclass(frozen=True, slots=True)
class BundleSizeReport:
    """Unity 编译后的单个 bundle 尺寸与分类占用。"""

    name: str
    compressed_kb: float
    uncompressed_kb: float
    categories: tuple[tuple[str, float, float], ...]


def _to_kb(value: str, unit: str) -> float:
    """把 Unity 的体积文本换算成 KB。"""
    return float(value) * UNIT_TO_KB[unit]


def _parse_size_text(text: str) -> float:
    """解析 "1.2 mb" 这类体积文本。"""
    parts = text.strip().split()
    if len(parts) < 2:
        return 0.0
    return _to_kb(parts[0], parts[1].upper())


def parse_bundle_sizes(log_file: Path) -> list[BundleSizeReport]:
    """解析 Unity 日志里的 bundle 编译尺寸与分类占用，忽略源文件清单。"""
    if not log_file.is_file():
        return []

    reports: list[BundleSizeReport] = []
    name = ""
    compressed_kb = 0.0
    uncompressed_kb = 0.0
    categories: list[tuple[str, float, float]] = []
    in_categories = False

    for raw_line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.rstrip()
        if line.startswith(BUNDLE_NAME_PREFIX):
            name = line[len(BUNDLE_NAME_PREFIX):].strip()
            compressed_kb = 0.0
            uncompressed_kb = 0.0
            categories = []
            in_categories = False
            continue

        if not name:
            continue

        if line.startswith(BUNDLE_COMPRESSED_PREFIX):
            compressed_kb = _parse_size_text(line[len(BUNDLE_COMPRESSED_PREFIX):])
            continue

        if line.startswith(CATEGORY_START_PREFIX):
            in_categories = True
            continue

        if line.startswith(BUNDLE_UNCOMPRESSED_PREFIX):
            uncompressed_kb = _parse_size_text(line[len(BUNDLE_UNCOMPRESSED_PREFIX):])
            in_categories = False
            continue

        if in_categories:
            matched = CATEGORY_PATTERN.match(line.strip())
            if matched is not None:
                categories.append(
                    (
                        matched.group(1).strip(),
                        _to_kb(matched.group(2), matched.group(3).upper()),
                        float(matched.group(4)),
                    )
                )
            continue

        if set(line.strip()) == {"-"}:
            reports.append(
                BundleSizeReport(name, compressed_kb, uncompressed_kb, tuple(categories))
            )
            name = ""
            categories = []

    if name:
        reports.append(BundleSizeReport(name, compressed_kb, uncompressed_kb, tuple(categories)))

    return reports


def print_bundle_sizes(log_file: Path) -> None:
    """打印 Unity 编译后的 bundle 尺寸与分类占用。"""
    reports = parse_bundle_sizes(log_file)
    if not reports:
        return

    print("[package_shader] Unity 编译尺寸（含变体编译数据）：")
    for report in reports:
        print(
            f"  {report.name}  压缩 {report.compressed_kb:.1f} KB / 未压缩 {report.uncompressed_kb:.1f} KB"
        )
        for category_name, size_kb, percent in report.categories:
            is_total = category_name.startswith("Total ")
            if size_kb <= 0.0 or is_total:
                continue
            print(f"      {category_name:<22}{size_kb:9.1f} KB {percent:5.1f}%")


def build_unity_command(
    unity_exe: Path,
    project_dir: Path,
    output_dir: Path,
    platform: str,
    log_file: Path,
    shader_container_output_root: str = DEFAULT_SHADER_CONTAINER_OUTPUT_ROOT,
) -> list[str]:
    """构造 Unity 批处理命令，并传入 project 容器输出根目录。"""
    if not unity_exe.is_file():
        raise FileNotFoundError(unity_exe)
    if not project_dir.is_dir():
        raise FileNotFoundError(project_dir)

    container_output_root = resolve_shader_container_output_root(shader_container_output_root)
    command = [
        str(unity_exe),
        "-batchmode",
        "-quit",
        "-projectPath",
        str(project_dir),
        "-executeMethod",
        EXECUTE_METHOD,
        "-logFile",
        str(log_file),
        "-BUILD_SHADER",
        "BUILD_TARGET_NAME=" + resolve_platform(platform),
        "RES_OUT_PUT_DIR_PATH=" + str(output_dir),
        "SHADER_CONTAINER_OUTPUT_ROOT=" + container_output_root,
    ]
    return command


def clear_shader_cache(project_dir: Path) -> list[str]:
    """删除 Unity Shader 缓存，强制重新编译变体。"""
    removed: list[str] = []
    for relative in SHADER_CACHE_PATHS:
        target = project_dir / relative
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            removed.append(relative)
        elif target.is_file():
            target.unlink(missing_ok=True)
            removed.append(relative)
    if removed:
        print("[package_shader] 已清理 Shader 缓存：" + "，".join(removed))
    else:
        print("[package_shader] 未找到 Shader 缓存，跳过清理")
    return removed


def restore_non_shader_databases(repo_dir: Path) -> None:
    """还原 Shader 任务不拥有的五个客户端资源库。

    Unity 每次只构建一个资源域时，也会把本次清单写成五个只含 Shader 记录的数据库。
    这些文件由各业务资源任务维护并包含完整记录；Shader 任务若提交它们，会把 UI
    等已有 Bundle 从数据库删除。已跟踪文件恢复为仓库版本，首次构建产生的新文件直接清理。
    """
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), "ls-files", "--", *NON_SHADER_DATABASE_PATHS],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip()
        raise RuntimeError(f"读取 Shader 数据库基线失败：{detail}")

    tracked_paths = {line for line in completed.stdout.splitlines() if line}
    for relative_path in NON_SHADER_DATABASE_PATHS:
        target_path = repo_dir / relative_path
        if relative_path in tracked_paths:
            restored = subprocess.run(
                ["git", "-C", str(repo_dir), "checkout", "--", relative_path],
                capture_output=True,
                text=True,
                check=False,
            )
            if restored.returncode != 0:
                raise RuntimeError(restored.stderr.strip())
        elif target_path.exists():
            target_path.unlink()

    print("[package_shader] 已还原非 Shader 资源数据库")


def resolve_log_root(explicit: Path | None) -> Path:
    """解析日志根目录：显式指定优先，其次 Jenkins 的 WORKSPACE，最后当前目录。"""
    if explicit is not None:
        return explicit.resolve()
    workspace = os.environ.get("WORKSPACE", "").strip()
    base = Path(workspace) if workspace else Path.cwd()
    return (base / "log").resolve()


def build_log_name(suffix: str = LOG_FILE_SUFFIX) -> str:
    """生成日志文件名：Jenkins 用构建号，本地用时间戳。"""
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    if build_number.isdigit():
        return f"{int(build_number):05d}{suffix}"
    return datetime.now().strftime("%Y%m%d_%H%M%S") + suffix


def rotate_logs(log_root: Path, suffix: str = LOG_FILE_SUFFIX, keep: int = LOG_KEEP_COUNT) -> None:
    """只保留最近的若干份日志。"""
    logs = sorted(
        log_root.glob("*" + suffix),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for old_log in logs[keep:]:
        old_log.unlink()


def print_log_tail(log_file: Path, lines: int = LOG_TAIL_LINES) -> None:
    """失败时把 Unity 日志尾部输出到控制台。"""
    if not log_file.is_file():
        print(f"[package_shader] 未找到 Unity 日志：{log_file}", file=sys.stderr)
        return
    content = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    print(f"[package_shader] Unity 日志尾部（{log_file}）：", file=sys.stderr)
    for line in content[-lines:]:
        print("[unity] " + line, file=sys.stderr)


def package_shader(
    project_dir: Path,
    *,
    unity_exe: Path | None = None,
    platform: str = "windows",
    output_dir: Path | None = None,
    repo: str = "",
    repo_dir: Path | None = None,
    branch: str = "main",
    commit: bool = False,
    push_remote: bool = False,
    commit_message: str = "",
    timeout: float = 3600.0,
    log_dir: Path | None = None,
    clear_cache: bool = False,
    shader_container_output_root: str = DEFAULT_SHADER_CONTAINER_OUTPUT_ROOT,
) -> ShaderPackageResult:
    """运行 Unity Shader 打包，并按需提交资源仓库。"""
    active_unity = unity_exe or Path(os.environ.get("UNITY_EXE", DEFAULT_UNITY_EXE))
    project_root = project_dir.resolve()
    if clear_cache:
        clear_shader_cache(project_root)

    log_root = resolve_log_root(log_dir)
    log_root.mkdir(parents=True, exist_ok=True)
    rotate_logs(log_root)
    log_file = log_root / build_log_name()

    active_repo_dir: Path | None = None
    if repo:
        active_repo_dir = (repo_dir or Path("BuildRes")).resolve()
        is_repo_exists = active_repo_dir.is_dir()
        if is_repo_exists:
            restore_non_shader_databases(active_repo_dir)
        ensure_repo(repo, active_repo_dir, branch)
        target_output = active_repo_dir
    else:
        if output_dir is None:
            raise ValueError("缺少 output_dir 或 repo")
        target_output = output_dir.resolve()

    target_output.mkdir(parents=True, exist_ok=True)
    command = build_unity_command(
        active_unity,
        project_root,
        target_output,
        platform,
        log_file,
        shader_container_output_root,
    )
    print("[package_shader] " + " ".join(command))
    print(f"[package_shader] Unity 日志={log_file}")

    try:
        completed = subprocess.run(command, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Unity Shader 打包超时") from error
    finally:
        if active_repo_dir is not None:
            restore_non_shader_databases(active_repo_dir)

    if completed.returncode != 0:
        print_log_tail(log_file)
        raise RuntimeError(
            f"Unity Shader 打包失败，退出码 {completed.returncode}，日志 {log_file}"
        )

    print_bundle_sizes(log_file)

    committed = False
    pushed = False
    if commit:
        if active_repo_dir is None:
            raise ValueError("提交资源仓库需要同时提供 repo")
        message = commit_message or DEFAULT_COMMIT_MESSAGE
        committed = commit_paths(active_repo_dir, list(SHADER_COMMIT_PATHS), message)
        print(f"[package_shader] 资源提交={'已提交' if committed else '无改动'}")
        if committed and push_remote:
            push(active_repo_dir, branch)
            pushed = True
            print("[package_shader] 资源仓库已推送")

    return ShaderPackageResult(target_output, committed, pushed)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="Shader 打包：Unity batchmode + 资源提交")
    parser.add_argument("--project", required=True, help="Unity 工程目录")
    parser.add_argument("--unity", default="", help="Unity 可执行文件，默认读 UNITY_EXE 或内置路径")
    parser.add_argument(
        "--platform", default="windows", choices=["windows", "android", "ios", "webgl"]
    )
    parser.add_argument("--output", default="", help="输出目录；使用 --repo 时可省略")
    parser.add_argument("--repo", default="", help="资源仓库地址或本地路径")
    parser.add_argument("--repo-dir", default="BuildRes", help="资源仓库工作目录")
    parser.add_argument("--branch", default="main", help="资源仓库分支")
    parser.add_argument("--commit", action="store_true", help="打包后提交资源仓库")
    parser.add_argument("--push", action="store_true", help="提交后推送资源仓库")
    parser.add_argument("--commit-message", default="", help="提交说明")
    parser.add_argument("--timeout", type=float, default=3600.0, help="Unity 超时秒数")
    parser.add_argument("--log-dir", default="", help="Unity 日志目录，默认 WORKSPACE/log")
    parser.add_argument("--clear-cache", action="store_true", help="打包前清空 Unity Shader 缓存")
    parser.add_argument(
        "--shader-container-root",
        default=DEFAULT_SHADER_CONTAINER_OUTPUT_ROOT,
        help="project 内 ShaderContainer 输出根目录，必须是 Assets 下的路径",
    )
    args = parser.parse_args(argv)

    try:
        result = package_shader(
            Path(args.project),
            unity_exe=Path(args.unity) if args.unity else None,
            platform=args.platform,
            output_dir=Path(args.output) if args.output else None,
            repo=args.repo,
            repo_dir=Path(args.repo_dir) if args.repo_dir else None,
            branch=args.branch,
            commit=args.commit,
            push_remote=args.push,
            commit_message=args.commit_message,
            timeout=args.timeout,
            log_dir=Path(args.log_dir) if args.log_dir else None,
            clear_cache=args.clear_cache,
            shader_container_output_root=args.shader_container_root,
        )
    except Exception as error:  # noqa: BLE001 - CLI 边界统一转退出码
        print(f"[package_shader] 失败：{error}", file=sys.stderr)
        return 1

    print(f"[package_shader] 输出={result.output_dir}")
    print(f"[package_shader] 日志目录={resolve_log_root(Path(args.log_dir) if args.log_dir else None)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

