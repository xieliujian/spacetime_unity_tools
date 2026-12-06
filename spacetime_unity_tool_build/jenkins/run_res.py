"""Jenkins 资源打包入口：更新子模块并调用 build 工具的 package_res。

Jenkins 构建步骤：

    git -c url.https://github.com/.insteadOf=git@github.com: submodule update --init --recursive client/spacetime_unity_tools client/spacetime_unity_packages
    python client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_res.py

由 BUILD_CONFIG、BUILD_SHADER、BUILD_UI 参数决定执行哪些任务。
RES_PLATFORM 决定资源落到哪个仓库，windows 用 res_standalone，android 用 res_android。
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
TOOL_ENTRY = MODULE_DIR.parent / "package_res.py"
RESOURCE_REPOS = {
    "windows": "https://github.com/xieliujian/spacetime_game_template_res_standalone.git",
    "android": "https://github.com/xieliujian/spacetime_game_template_res_android.git",
}
REPO_SUBDIRS = {
    "windows": "BuildRes",
    "android": "BuildRes_android",
}
DEFAULT_PLATFORM = "windows"
TASKS = (
    ("BUILD_CONFIG", "配置打包"),
    ("BUILD_SHADER", "Shader 打包"),
    ("BUILD_UI", "UI 打包"),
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

    platform = os.environ.get("RES_PLATFORM", DEFAULT_PLATFORM).strip().lower()
    resource_repo = RESOURCE_REPOS.get(platform)
    is_platform_known = resource_repo is not None
    if not is_platform_known:
        print(f"[run_res] 未知资源平台：{platform}", file=sys.stderr)
        _report("失败：未知资源平台 " + platform)
        return 1

    repo_subdir = REPO_SUBDIRS[platform]
    tasks = _selected_tasks()
    if not tasks:
        _report("失败：未勾选 BUILD_CONFIG、BUILD_SHADER 或 BUILD_UI")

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

        if not TOOL_ENTRY.is_file():
            print(f"[run_res] 找不到工具入口：{TOOL_ENTRY}", file=sys.stderr)
            _report("失败：找不到 package_res.py 工具入口")
            return 1

        command = [
            sys.executable,
            str(TOOL_ENTRY),
            "--input",
            "design/table",
            "--project",
            "client/project",
            "--platform",
            platform,
            "--repo",
            resource_repo,
            "--repo-dir",
            str(root.parent / repo_subdir),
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

