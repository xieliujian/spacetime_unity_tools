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
DEFAULT_UNITY_EXE = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
PLATFORM_NAMES = {"windows": "standalone", "android": "android", "ios": "ios"}
DEFAULT_COMMIT_MESSAGE = "[Shader] 更新 Shader 打包产物"
LOG_FILE_SUFFIX = "_other_shader.log"
LOG_KEEP_COUNT = 25
LOG_TAIL_LINES = 40
CATEGORY_START_PREFIX = "Uncompressed usage by category"
BUNDLE_NAME_PREFIX = "Bundle Name:"
BUNDLE_COMPRESSED_PREFIX = "Compressed Size:"
BUNDLE_UNCOMPRESSED_PREFIX = "Complete build size"
USED_ASSETS_PREFIX = "Used Assets and files from the Resources folder"
USED_ASSET_PATTERN = re.compile(
    r"^\s*([\d.]+)\s*(kb|mb|b)\s+([\d.]+)%\s+(\S.*)$",
    re.IGNORECASE,
)
CATEGORY_PATTERN = re.compile(
    r"^(.+?)\s+([\d.]+)\s*(kb|mb|b)\s+([\d.]+)%",
    re.IGNORECASE,
)
UNIT_TO_KB = {"B": 1.0 / 1024.0, "KB": 1.0, "MB": 1024.0}
SHADER_CACHE_PATHS = ("Library/ShaderCache", "Library/ShaderCache.db")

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


@dataclass(frozen=True, slots=True)
class BundleSize:
    """单个 AssetBundle 文件的体积，单位 KB。"""

    name: str
    size_kb: float


@dataclass(frozen=True, slots=True)
class UsedAsset:
    """Unity 打包报告里的单个资源占用。"""

    path: str
    size_kb: float
    percent: float


@dataclass(frozen=True, slots=True)
class CategoryUsage:
    """Unity 打包报告里的分类占用（纹理、Shader、文件头等）。"""

    name: str
    size_kb: float
    percent: float


@dataclass(frozen=True, slots=True)
class BundleReport:
    """Unity 打包报告里的单个 bundle 统计。"""

    name: str
    compressed_kb: float
    uncompressed_kb: float
    categories: tuple[CategoryUsage, ...]
    assets: tuple[UsedAsset, ...]


def _to_kb(value: str, unit: str) -> float:
    """把体积换算成 KB。"""
    return float(value) * UNIT_TO_KB[unit]


def _parse_size_text(text: str) -> float:
    """解析 Unity 的 "26.7 kb" 这类体积文本。"""
    parts = text.strip().split()
    if len(parts) < 2:
        return 0.0
    return _to_kb(parts[0], parts[1].upper())


def parse_bundle_reports(log_file: Path) -> list[BundleReport]:
    """解析 Unity 日志里的 bundle 报告块（Bundle Name / 分类体积 / Used Assets）。"""
    if not log_file.is_file():
        return []

    reports: list[BundleReport] = []
    name = ""
    compressed_kb = 0.0
    uncompressed_kb = 0.0
    categories: list[CategoryUsage] = []
    assets: list[UsedAsset] = []
    in_categories = False
    in_used_assets = False

    for raw_line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.rstrip()
        if line.startswith(BUNDLE_NAME_PREFIX):
            name = line[len(BUNDLE_NAME_PREFIX):].strip()
            compressed_kb = 0.0
            uncompressed_kb = 0.0
            categories = []
            assets = []
            in_categories = False
            in_used_assets = False
            continue

        if not name:
            continue

        if line.startswith(BUNDLE_COMPRESSED_PREFIX):
            compressed_kb = _parse_size_text(line[len(BUNDLE_COMPRESSED_PREFIX):])
            continue

        if line.startswith(CATEGORY_START_PREFIX):
            in_categories = True
            in_used_assets = False
            continue

        if line.startswith(BUNDLE_UNCOMPRESSED_PREFIX):
            uncompressed_kb = _parse_size_text(line[len(BUNDLE_UNCOMPRESSED_PREFIX):])
            in_categories = False
            continue

        if line.startswith(USED_ASSETS_PREFIX):
            in_used_assets = True
            in_categories = False
            continue

        if in_categories:
            matched_category = CATEGORY_PATTERN.match(line.strip())
            if matched_category is not None:
                category_size_kb = _to_kb(matched_category.group(2), matched_category.group(3).upper())
                categories.append(
                    CategoryUsage(
                        matched_category.group(1).strip(),
                        category_size_kb,
                        float(matched_category.group(4)),
                    )
                )
            continue

        if not in_used_assets:
            continue

        if line.strip() == "":
            continue

        matched_asset = USED_ASSET_PATTERN.match(line)
        if matched_asset is not None:
            asset_size_kb = _to_kb(matched_asset.group(1), matched_asset.group(2).upper())
            assets.append(
                UsedAsset(matched_asset.group(4).strip(), asset_size_kb, float(matched_asset.group(3)))
            )
            continue

        if set(line.strip()) == {"-"}:
            reports.append(
                BundleReport(name, compressed_kb, uncompressed_kb, tuple(categories), tuple(assets))
            )
            name = ""
            categories = []
            assets = []
            in_categories = False
            in_used_assets = False

    if name:
        reports.append(BundleReport(name, compressed_kb, uncompressed_kb, tuple(categories), tuple(assets)))

    return reports


def collect_bundle_sizes(output_dir: Path) -> list[BundleSize]:
    """统计输出目录下 AssetBundle 文件体积。"""
    bundles: list[BundleSize] = []
    for path in sorted(output_dir.rglob("*.assetbundle")):
        bundles.append(BundleSize(path.name, path.stat().st_size / 1024.0))
    return bundles


def collect_shader_ranking(reports: list[BundleReport]) -> list[tuple[str, float, float, str]]:
    """汇总所有 bundle 里的 shader 资源，按体积降序返回（路径、KB、占比、所属 bundle）。"""
    rows: list[tuple[str, float, float, str]] = []
    for report in reports:
        for asset in report.assets:
            lower_path = asset.path.lower()
            is_shader = lower_path.endswith(".shader") or lower_path.endswith(".shadervariants")
            if is_shader:
                rows.append((asset.path, asset.size_kb, asset.percent, report.name))
    rows.sort(key=lambda row: row[1], reverse=True)
    return rows


def report_sizes(log_file: Path, output_dir: Path) -> None:
    """生成 Shader 尺寸报表：bundle 体积与按体积降序的 shader 列表。"""
    bundles = collect_bundle_sizes(output_dir)
    reports = parse_bundle_reports(log_file)
    if not bundles and not reports:
        return

    lines: list[str] = ["=== Shader 打包尺寸 ===", "bundle 文件："]
    for bundle in bundles:
        lines.append(f"  {bundle.name}  {bundle.size_kb:.1f} KB")
    total_bundle_kb = sum(bundle.size_kb for bundle in bundles)
    lines.append(f"  bundle 合计  {total_bundle_kb:.1f} KB")

    ranking = collect_shader_ranking(reports)
    if ranking:
        total_shader_kb = sum(row[1] for row in ranking)
        lines.append("")
        lines.append(f"Shader 体积排序（{len(ranking)} 个，合计 {total_shader_kb:.1f} KB）：")
        for shader_path, size_kb, percent, bundle_name in ranking:
            lines.append(f"  {size_kb:9.1f} KB {percent:5.1f}%  {shader_path}  [{bundle_name}]")

    report_text = chr(10).join(lines) + chr(10)
    report_file = log_file.with_name(log_file.stem + "_size_report.txt")
    report_file.write_text(report_text, encoding="utf-8")
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(chr(10) + report_text)

    print("[package_shader] 尺寸报表=" + str(report_file))
    for line in lines:
        print("[package_shader] " + line)


def resolve_platform(value: str) -> str:
    """把命令行平台名转成 Unity 的 BUILD_TARGET_NAME。"""
    key = value.strip().lower()
    if key not in PLATFORM_NAMES:
        raise ValueError(f"不支持的平台: {value}")
    return PLATFORM_NAMES[key]


def build_unity_command(
    unity_exe: Path,
    project_dir: Path,
    output_dir: Path,
    platform: str,
    log_file: Path,
) -> list[str]:
    """构造 Unity 批处理命令。"""
    if not unity_exe.is_file():
        raise FileNotFoundError(unity_exe)
    if not project_dir.is_dir():
        raise FileNotFoundError(project_dir)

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


def resolve_log_root(explicit: Path | None) -> Path:
    """解析日志根目录：显式指定优先，其次 Jenkins 的 WORKSPACE，最后当前目录。"""
    if explicit is not None:
        return explicit.resolve()
    workspace = os.environ.get("WORKSPACE", "").strip()
    base = Path(workspace) if workspace else Path.cwd()
    return (base / "log").resolve()


def build_log_name() -> str:
    """生成日志文件名：Jenkins 用构建号，本地用时间戳。"""
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    if build_number.isdigit():
        return f"{int(build_number):05d}{LOG_FILE_SUFFIX}"
    return datetime.now().strftime("%Y%m%d_%H%M%S") + LOG_FILE_SUFFIX


def rotate_logs(log_root: Path, keep: int = LOG_KEEP_COUNT) -> None:
    """只保留最近的若干份日志。"""
    logs = sorted(
        log_root.glob("*" + LOG_FILE_SUFFIX),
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
        ensure_repo(repo, active_repo_dir, branch)
        target_output = active_repo_dir
    else:
        if output_dir is None:
            raise ValueError("缺少 output_dir 或 repo")
        target_output = output_dir.resolve()

    target_output.mkdir(parents=True, exist_ok=True)
    command = build_unity_command(active_unity, project_root, target_output, platform, log_file)
    print("[package_shader] " + " ".join(command))
    print(f"[package_shader] Unity 日志={log_file}")

    try:
        completed = subprocess.run(command, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Unity Shader 打包超时") from error

    if completed.returncode != 0:
        print_log_tail(log_file)
        raise RuntimeError(
            f"Unity Shader 打包失败，退出码 {completed.returncode}，日志 {log_file}"
        )

    report_sizes(log_file, target_output)

    committed = False
    pushed = False
    if commit:
        if active_repo_dir is None:
            raise ValueError("提交资源仓库需要同时提供 repo")
        message = commit_message or DEFAULT_COMMIT_MESSAGE
        committed = commit_paths(active_repo_dir, ["."], message)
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
        "--platform", default="windows", choices=["windows", "android", "ios"]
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
        )
    except Exception as error:  # noqa: BLE001 - CLI 边界统一转退出码
        print(f"[package_shader] 失败：{error}", file=sys.stderr)
        return 1

    print(f"[package_shader] 输出={result.output_dir}")
    print(f"[package_shader] 日志目录={resolve_log_root(Path(args.log_dir) if args.log_dir else None)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

