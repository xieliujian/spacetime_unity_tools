"""Jenkins 资源打包入口：更新子模块并调用 build 工具的 package_res。

Jenkins 构建步骤：

    git -c url.https://github.com/.insteadOf=git@github.com: submodule update --init --recursive client/spacetime_unity_tools client/spacetime_unity_packages
    python client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_res.py

由 BUILD_CONFIG、BUILD_SHADER 参数决定执行哪些任务，其余路径固定。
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
)
TOOL_ENTRY_NAME = "spacetime_unity_tool_build/package_res.py"
RESOURCE_REPO = "https://github.com/xieliujian/spacetime_game_template_res.git"
REPO_SUBDIR = "BuildRes"
TASKS = (
    ("BUILD_CONFIG", "配置打包"),
    ("BUILD_SHADER", "Shader 打包"),
)


def _find_template_root(start: Path) -> Path | None:
    """向上查找模板仓库根目录：同时存在 design/table 与 client/spacetime_unity_tools。"""
    for candidate in (start, *start.parents):
        has_table = (candidate / "design" / "table").is_dir()
        has_tools = (candidate / "client" / "spacetime_unity_tools").is_dir()
        if has_table and has_tools:
            return candidate
    return None


def _selected_tasks() -> list[str]:
    """读取 BUILD_CONFIG、BUILD_SHADER，返回已勾选任务的中文名称。"""
    names: list[str] = []
    for key, label in TASKS:
        value = os.environ.get(key, "").strip().lower()
        if value in ("1", "true", "yes", "on"):
            names.append(label)
    return names


def _report(text: str) -> None:
    """输出 Jenkins 描述行，构建列表会显示这行内容。"""
    print("[结果] " + text, flush=True)


def _run(command: list[str], cwd: Path) -> None:
    """执行命令，失败时抛出异常。"""
    print("[run_res] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def main() -> int:
    """更新子模块并调用 package_res。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_res] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    tasks = _selected_tasks()
    if not tasks:
        _report("失败：未勾选 BUILD_CONFIG 或 BUILD_SHADER")

    tool_entry = root / "client" / TOOL_ENTRY_NAME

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

        if not tool_entry.is_file():
            print(f"[run_res] 找不到工具入口：{tool_entry}", file=sys.stderr)
            _report("失败：找不到 package_res.py 工具入口")
            return 1

        command = [
            sys.executable,
            str(tool_entry),
            "--input",
            "design/table",
            "--project",
            "client/project",
            "--repo",
            RESOURCE_REPO,
            "--repo-dir",
            str(root.parent / REPO_SUBDIR),
            "--commit",
            "--push",
        ]
        _run(command, root)
    except subprocess.CalledProcessError as error:
        print(f"[run_res] 失败：{error}", file=sys.stderr)
        if tasks:
            _report("失败：" + "、".join(tasks) + "，原因见控制台")
        return 1

    if tasks:
        _report("成功：" + "、".join(tasks))
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())

