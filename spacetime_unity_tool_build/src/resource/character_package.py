"""角色打包编排：先导出 zout 程序资源，再调用 Unity batchmode 生成角色 AssetBundle 并提交资源仓库。

Python 负责编排与提交，真正的 zout 导出与 AssetBundle 生成由 Unity 编辑器批处理完成。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from resource.git_repo import commit_paths, ensure_repo, push
from resource.shader_package import (
    DEFAULT_UNITY_EXE,
    build_log_name,
    print_bundle_sizes,
    print_log_tail,
    resolve_log_root,
    resolve_platform,
    rotate_logs,
)

BUILD_EXECUTE_METHOD = "ST.Core.Builder.Build"
EXPORT_EXECUTE_METHOD = "ST.Core.CharacterZoutExporter.Export"
BUILD_LOG_SUFFIX = "_other_character.log"
EXPORT_LOG_SUFFIX = "_character_zout.log"
DEFAULT_COMMIT_MESSAGE = "[Character] 更新角色打包产物"
LOG_KEEP_COUNT = 25
CHARACTER_COMMIT_PATHS = ("character", "assetbundledb_character.txt")
NON_CHARACTER_OUTPUT_PATHS = (
    "depend",
    "builds.txt",
    "assetbundledb_scene.txt",
    "assetbundledb_other.txt",
    "assetbundledb_ui.txt",
    "assetbundledb_particle.txt",
)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


@dataclass(frozen=True, slots=True)
class CharacterPackageResult:
    """一次角色打包的结果摘要。"""

    output_dir: Path
    committed: bool
    pushed: bool


def restore_build_artifacts(repo_dir: Path) -> None:
    """还原角色任务不提交的构建产物，避免覆盖其他资源库。"""
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), "checkout", "--", *NON_CHARACTER_OUTPUT_PATHS],
        capture_output=True,
        check=False,
    )
    is_restored = completed.returncode == 0
    if is_restored:
        print("[package_character] 已还原非角色产物")


def build_export_command(unity_exe: Path, project_dir: Path, log_file: Path) -> list[str]:
    """构造 zout 程序资源导出的 Unity 批处理命令。"""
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
        EXPORT_EXECUTE_METHOD,
        "-logFile",
        str(log_file),
    ]
    return command


def build_unity_command(
    unity_exe: Path,
    project_dir: Path,
    output_dir: Path,
    platform: str,
    log_file: Path,
) -> list[str]:
    """构造角色 AssetBundle 打包的 Unity 批处理命令。"""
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
        BUILD_EXECUTE_METHOD,
        "-logFile",
        str(log_file),
        "-BUILD_CHARACTER",
        "BUILD_TARGET_NAME=" + resolve_platform(platform),
        "RES_OUT_PUT_DIR_PATH=" + str(output_dir),
    ]
    return command


def package_character(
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
) -> CharacterPackageResult:
    """运行 zout 导出与 Unity 角色打包，并按需提交资源仓库。"""
    active_unity = unity_exe or Path(os.environ.get("UNITY_EXE", DEFAULT_UNITY_EXE))
    project_root = project_dir.resolve()

    log_root = resolve_log_root(log_dir)
    log_root.mkdir(parents=True, exist_ok=True)
    rotate_logs(log_root, EXPORT_LOG_SUFFIX, LOG_KEEP_COUNT)
    rotate_logs(log_root, BUILD_LOG_SUFFIX, LOG_KEEP_COUNT)
    export_log_file = log_root / build_log_name(EXPORT_LOG_SUFFIX)
    build_log_file = log_root / build_log_name(BUILD_LOG_SUFFIX)

    active_repo_dir: Path | None = None
    if repo:
        active_repo_dir = (repo_dir or Path("BuildRes")).resolve()
        is_repo_exists = active_repo_dir.is_dir()
        if is_repo_exists:
            restore_build_artifacts(active_repo_dir)
        ensure_repo(repo, active_repo_dir, branch)
        target_output = active_repo_dir
    else:
        if output_dir is None:
            raise ValueError("缺少 output_dir 或 repo")
        target_output = output_dir.resolve()

    target_output.mkdir(parents=True, exist_ok=True)

    # 第一步：把美术 FBX 导出为 zout 程序资源（mesh / bone / anim / controller / 组合 prefab）
    export_command = build_export_command(active_unity, project_root, export_log_file)
    print("[package_character] " + " ".join(export_command))
    print(f"[package_character] zout 导出日志={export_log_file}")
    try:
        export_completed = subprocess.run(export_command, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Unity 角色 zout 导出超时") from error
    if export_completed.returncode != 0:
        print_log_tail(export_log_file)
        raise RuntimeError(
            f"Unity 角色 zout 导出失败，退出码 {export_completed.returncode}，日志 {export_log_file}"
        )

    # 第二步：把 zout 程序资源打成角色 AssetBundle 并写入资源仓库
    command = build_unity_command(active_unity, project_root, target_output, platform, build_log_file)
    print("[package_character] " + " ".join(command))
    print(f"[package_character] Unity 日志={build_log_file}")
    try:
        completed = subprocess.run(command, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Unity 角色打包超时") from error
    if completed.returncode != 0:
        print_log_tail(build_log_file)
        raise RuntimeError(
            f"Unity 角色打包失败，退出码 {completed.returncode}，日志 {build_log_file}"
        )

    print_bundle_sizes(build_log_file)

    if active_repo_dir is not None:
        restore_build_artifacts(active_repo_dir)

    committed = False
    pushed = False
    if commit:
        if active_repo_dir is None:
            raise ValueError("提交资源仓库需要同时提供 repo")
        message = commit_message or DEFAULT_COMMIT_MESSAGE
        committed = commit_paths(active_repo_dir, list(CHARACTER_COMMIT_PATHS), message)
        print(f"[package_character] 资源提交={'已提交' if committed else '无改动'}")
        if committed and push_remote:
            push(active_repo_dir, branch)
            pushed = True
            print("[package_character] 资源仓库已推送")

    return CharacterPackageResult(target_output, committed, pushed)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="角色打包：zout 导出 + Unity batchmode + 资源提交")
    parser.add_argument("--project", required=True, help="角色的 Unity 工程目录")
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
    parser.add_argument("--timeout", type=float, default=3600.0, help="单个 Unity 步骤的超时秒数")
    parser.add_argument("--log-dir", default="", help="Unity 日志目录，默认 WORKSPACE/log")
    args = parser.parse_args(argv)

    try:
        result = package_character(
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
        )
    except Exception as error:  # noqa: BLE001 - CLI 边界统一转退出码
        print(f"[package_character] 失败：{error}", file=sys.stderr)
        return 1

    print(f"[package_character] 输出={result.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
