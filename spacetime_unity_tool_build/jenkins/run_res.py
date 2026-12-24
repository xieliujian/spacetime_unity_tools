"""Jenkins 资源打包入口：更新子模块并按勾选任务调用 build 工具的 package_res。

Jenkins 构建步骤：

    git -c url.https://github.com/.insteadOf=git@github.com: submodule update --init --recursive client/spacetime_unity_tools client/spacetime_unity_packages
    python client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_res.py

由 BUILD_CONFIG、BUILD_SHADER、BUILD_UI 参数决定执行哪些任务。
UI 打包使用 client/art/ui 工程，预制体通过 Assets/EmptyScript 的占位脚本绑定面板组件。
RES_PLATFORM 决定使用 config/platforms.json 里的哪套平台配置。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from auto_upload import notify_upload
from core.errors import ToolExecutionError
from core.platforms import BuildPlatform
from platform_config import (
    github_git_config_args,
    load_platform,
    remote_url_for_host,
    resolve_platform_name,
)

MODULE_DIR = Path(__file__).resolve().parent
SUBMODULES = (
    "client/spacetime_unity_tools",
    "client/spacetime_unity_packages",
)
TOOL_ENTRY = MODULE_DIR.parent / "package_res.py"
TASKS = (
    ("BUILD_CONFIG", "config", "配置打包"),
    ("BUILD_SHADER", "shader", "Shader 打包"),
    ("BUILD_UI", "ui", "UI 打包"),
)
TABLE_INPUT = "design/table"
GAME_PROJECT = "client/project"
UI_PROJECT = "client/art/ui"
TRUE_VALUES = ("1", "true", "yes", "on")


def _find_template_root(start: Path) -> Path | None:
    """向上查找模板仓库根目录：同时存在 design/table 与 client/spacetime_unity_tools。"""
    for candidate in (start, *start.parents):
        has_table = (candidate / "design" / "table").is_dir()
        has_tools = (candidate / "client" / "spacetime_unity_tools").is_dir()
        if has_table and has_tools:
            return candidate
    return None


def _selected_tasks() -> list[tuple[str, str]]:
    """读取 BUILD_CONFIG、BUILD_SHADER、BUILD_UI，返回已勾选任务的开关与中文名称。"""
    selected: list[tuple[str, str]] = []
    for key, flag, label in TASKS:
        value = os.environ.get(key, "").strip().lower()
        is_enabled = value in ("1", "true", "yes", "on")
        if is_enabled:
            selected.append((flag, label))
    return selected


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

    platform = resolve_platform_name()
    platform_settings = load_platform(platform)
    is_platform_configured = platform_settings is not None
    if not is_platform_configured:
        print(f"[run_res] 平台配置里没有 {platform}", file=sys.stderr)
        _report("失败：平台配置缺少 " + platform)
        return 1

    resource_repo = remote_url_for_host(platform_settings["resource_repo"])
    repo_subdir = platform_settings["resource_dir"]
    publish_value = os.environ.get("PUBLISH_RESOURCES", "").strip().lower()
    should_publish = platform != "webgl" or publish_value in TRUE_VALUES
    if should_publish and not resource_repo:
        _report("失败：资源发布仓库未配置")
        return 1
    selected = _selected_tasks()
    if not selected:
        _report("失败：未勾选 BUILD_CONFIG、BUILD_SHADER 或 BUILD_UI")
        return 1

    task_labels = [label for _, label in selected]
    task_flags = ["--" + flag for flag, _ in selected]

    try:
        git_command = ["git", *github_git_config_args()]
        if os.name == "nt":
            git_command.extend(["-c", "url.https://github.com/.insteadOf=git@github.com:"])
        git_command.extend(["submodule", "update", "--init", "--recursive", *SUBMODULES])
        _run(git_command, root)

        if not TOOL_ENTRY.is_file():
            print(f"[run_res] 找不到工具入口：{TOOL_ENTRY}", file=sys.stderr)
            _report("失败：找不到 package_res.py 工具入口")
            return 1

        command = [
            sys.executable,
            str(TOOL_ENTRY),
            *task_flags,
            "--input",
            TABLE_INPUT,
            "--project",
            GAME_PROJECT,
            "--ui-project",
            UI_PROJECT,
            "--platform",
            platform,
        ]
        if should_publish:
            command.extend(
                [
                    "--repo",
                    resource_repo,
                    "--repo-dir",
                    str(root.parent / repo_subdir),
                    "--commit",
                    "--push",
                ]
            )
        else:
            command.extend(["--output", str(root.parent / repo_subdir)])
        _run(command, root)
        upload_handle = None
        is_mobile_platform = platform in ("android", "ios")
        if is_mobile_platform:
            upload_handle = notify_upload(
                BuildPlatform(platform),
                platform_settings,
                root.parent / repo_subdir,
            )
    except subprocess.CalledProcessError as error:
        print(f"[run_res] 失败：{error}", file=sys.stderr)
        _report("失败：" + "、".join(task_labels) + "，原因见控制台")
        return 1
    except (RuntimeError, ToolExecutionError, ValueError) as error:
        print(f"[run_res] 资源已推送但触发 Upload 失败：{error}", file=sys.stderr)
        _report("失败：" + "、".join(task_labels) + "，资源已推送但触发 Upload 失败")
        return 1

    upload_text = "，已触发 Upload" if is_mobile_platform and upload_handle is not None else ""
    _report("成功：" + "、".join(task_labels) + upload_text)
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        configurable_stream = cast(Any, _stream)
        if hasattr(_stream, "reconfigure"):
            configurable_stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())

