"""Jenkins Windows 独立包入口：更新子模块并构建 Windows Player。

用法：
    python run_package_win.py

输出目录固定为 publish/client/default/bin，运行时从同级 BuildRes 读取资源。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
SUBMODULES = (
    "client/spacetime_unity_tools",
    "client/spacetime_unity_packages",
    "publish/client/default/BuildRes",
)
UNITY_EXECUTE_METHOD = "ST.Core.PlayerBuilder.BuildWindows"
DEFAULT_UNITY_EXE = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
OUTPUT_RELATIVE = "publish/client/default/bin/game.exe"
CONFIG_RELATIVE = "publish/client/default/BuildConfig.json"
LOG_SUFFIX = "_win.log"
LOG_TAIL_LINES = 40
TRUE_VALUES = {"1", "true", "yes", "on"}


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


def main() -> int:
    """更新子模块并构建 Windows Player。"""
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

    unity_exe = Path(os.environ.get("UNITY_EXE", DEFAULT_UNITY_EXE))
    output_path = root / OUTPUT_RELATIVE
    log_dir = root / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    log_name = build_number if build_number else "local"
    log_path = log_dir / (log_name + LOG_SUFFIX)
    config_path = root / CONFIG_RELATIVE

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
                *SUBMODULES,
            ],
            root,
        )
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
        ]
        is_build_number_numeric = build_number.isdigit()
        if is_build_number_numeric:
            build_version = "0.0." + build_number
            unity_command.extend(["-BUILD_VERSION", build_version])
        _run(unity_command, root)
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