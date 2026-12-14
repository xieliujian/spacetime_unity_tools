"""Jenkins Windows 独立包入口：更新模板子模块并构建 Windows Player。

用法：
    python run_package_win.py

发布目录默认是模板仓库同级的 publish/，对应独立发布仓库
spacetime_game_template_public。构建完成后提交并推送 bin。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))
from package.csc_rsp import debug_define_response_file  # noqa: E402

TEMPLATE_SUBMODULES = (
    "client/spacetime_unity_tools",
    "client/spacetime_unity_packages",
)
PUBLISH_REPO = "https://github.com/xieliujian/spacetime_game_template_public.git"
PUBLISH_BRANCH = "main"
PUBLISH_DIR_NAME = "publish"
UNITY_EXECUTE_METHOD = "ST.Core.PlayerBuilder.BuildWindows"
DEFAULT_UNITY_EXE = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
OUTPUT_RELATIVE = "client/default/bin/game.exe"
OUTPUT_BIN_DIR = "client/default/bin"
CONFIG_RELATIVE = "client/project/BuildConfig.json"
LOG_SUFFIX = "_win.log"
LOG_TAIL_LINES = 40
TRUE_VALUES = {"1", "true", "yes", "on"}
LEGACY_PUBLISH_PATHS = ("BuildRes",)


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


def _run(command: list[str], cwd: Path) -> None:
    """执行命令，失败时抛出异常。"""
    print("[run_package_win] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def _print_log_tail(log_path: Path) -> None:
    """打印 Unity 日志尾部，便于 Jenkins 控制台定位失败原因。"""
    is_log_exists = log_path.is_file()
    if not is_log_exists:
        return

    content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    start_index = max(0, len(content) - LOG_TAIL_LINES)
    for line in content[start_index:]:
        print(line, flush=True)


def _ensure_publish_repo(publish_dir: Path) -> None:
    """克隆或更新独立发布仓库，并把 BuildRes 更新到资源仓库最新 main。"""
    is_repo_exists = (publish_dir / ".git").exists()
    if is_repo_exists:
        _run(
            ["git", "-C", str(publish_dir), "fetch", "origin", PUBLISH_BRANCH],
            publish_dir,
        )
        _run(
            ["git", "-C", str(publish_dir), "reset", "--hard", "origin/" + PUBLISH_BRANCH],
            publish_dir,
        )
    else:
        _run(
            ["git", "clone", "--branch", PUBLISH_BRANCH, PUBLISH_REPO, str(publish_dir)],
            publish_dir.parent,
        )

    _run(["git", "-C", str(publish_dir), "clean", "-fd", "client/default/bin"], publish_dir)
    _remove_dir(publish_dir / OUTPUT_BIN_DIR)
    _remove_legacy_publish_paths(publish_dir)
    _run(
        [
            "git",
            "-C",
            str(publish_dir),
            "submodule",
            "update",
            "--remote",
            "--init",
            "--recursive",
            "client/default/BuildRes",
        ],
        publish_dir,
    )


def _remove_legacy_publish_paths(publish_dir: Path) -> None:
    """删除旧目录结构遗留的顶层 BuildRes，避免单提交历史继续带上废弃子模块。"""
    for name in LEGACY_PUBLISH_PATHS:
        legacy_path = publish_dir / name
        is_legacy_exists = legacy_path.exists()
        if is_legacy_exists:
            shutil.rmtree(legacy_path, ignore_errors=True)
            print("[run_package_win] 已清理旧路径 " + name, flush=True)


def _remove_dir(target_dir: Path) -> None:
    """删除上一次构建的输出目录，避免已跟踪的残留文件被打进新包。"""
    is_dir_exists = target_dir.exists()
    if not is_dir_exists:
        return

    shutil.rmtree(target_dir, ignore_errors=True)
    print("[run_package_win] 已清理构建输出目录 " + str(target_dir), flush=True)


def _capture(command: list[str], cwd: Path) -> str:
    """执行命令并返回去掉首尾空白的标准输出。"""
    print("[run_package_win] " + " ".join(command), flush=True)
    completed = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    return completed.stdout.strip()


def _commit_publish_bin(publish_dir: Path, build_number: str, build_version: str) -> None:
    """提交并推送 bin 构建产物，按构建顺序追加普通提交。"""
    status = subprocess.run(
        ["git", "-C", str(publish_dir), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    has_changes = bool(status.stdout.strip())
    if not has_changes:
        print("[run_package_win] 发布仓库无变化，跳过提交", flush=True)
        return

    _run(["git", "-C", str(publish_dir), "add", "-A"], publish_dir)
    version_text = build_version if build_version else "local"
    message = f"[Windows] 打包 {build_number} {version_text}"
    _run(["git", "-C", str(publish_dir), "commit", "-m", message], publish_dir)
    _run(
        ["git", "-C", str(publish_dir), "push", "origin", PUBLISH_BRANCH],
        publish_dir,
    )
    print("[run_package_win] 已提交并推送构建产物", flush=True)


def main() -> int:
    """更新子模块、构建 Windows Player 并提交发布仓库。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_package_win] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    flag_value = os.environ.get("BUILD_WINDOWS", "true").strip().lower()
    is_enabled = flag_value in TRUE_VALUES
    if not is_enabled:
        _report("失败：未勾选 BUILD_WINDOWS")
        return 1

    debug_flag_value = os.environ.get("BUILD_DEBUG", "true").strip().lower()
    is_debug_enabled = debug_flag_value in TRUE_VALUES
    debug_value = "true"
    if not is_debug_enabled:
        debug_value = "false"

    unity_exe = Path(os.environ.get("UNITY_EXE", DEFAULT_UNITY_EXE))
    publish_dir = Path(os.environ.get("PUBLISH_DIR", str(root.parent / PUBLISH_DIR_NAME))).resolve()
    output_path = publish_dir / OUTPUT_RELATIVE
    config_path = root / CONFIG_RELATIVE
    log_dir = root / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    build_version = ""
    is_build_number_numeric = build_number.isdigit()
    if is_build_number_numeric:
        build_version = "0.0." + build_number
    log_name = build_number if build_number else "local"
    log_path = log_dir / (log_name + LOG_SUFFIX)

    try:
        _run(
            [
                "git",
                "-c",
                "url.https://github.com/.insteadOf=git@github.com:",
                "submodule",
                "update",
                "--init",
                "--recursive",
                *TEMPLATE_SUBMODULES,
            ],
            root,
        )
        _ensure_publish_repo(publish_dir)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        unity_command = [
            str(unity_exe),
            "-batchmode",
            "-quit",
            "-projectPath",
            str(root / "client" / "project"),
            "-executeMethod",
            UNITY_EXECUTE_METHOD,
            "-logFile",
            str(log_path),
            "-BUILD_OUTPUT",
            str(output_path),
            "-BUILD_CONFIG",
            str(config_path),
            "-BUILD_DEBUG",
            debug_value,
        ]
        if is_build_number_numeric:
            unity_command.extend(["-BUILD_VERSION", build_version])
        project_root = root / "client" / "project"
        with debug_define_response_file(project_root, is_debug_enabled):
            _run(unity_command, root)
        _commit_publish_bin(publish_dir, build_number or "local", build_version)
    except subprocess.CalledProcessError as error:
        print(f"[run_package_win] 失败：{error}", file=sys.stderr)
        _print_log_tail(log_path)
        _report("失败：Windows 打包，原因见控制台")
        return 1

    _report("成功：Windows 打包")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
