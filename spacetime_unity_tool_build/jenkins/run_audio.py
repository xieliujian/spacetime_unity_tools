"""Jenkins 音效打包入口：更新子模块后把 FMOD 银行同步到资源仓库。

Jenkins 构建步骤：

    git -c url.https://github.com/.insteadOf=git@github.com: submodule update --init --recursive client/spacetime_unity_tools client/spacetime_unity_packages
    python client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_audio.py

由 BUILD_AUDIO 参数决定是否执行。RES_PLATFORM 决定使用 config/platforms.json
里的哪套银行来源与资源仓库。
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
TOOL_ENTRY = MODULE_DIR.parent / "src" / "package_audio.py"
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
    print("[run_audio] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def main() -> int:
    """更新子模块并把银行同步到资源仓库。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_audio] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    platform = resolve_platform_name()
    platform_settings = load_platform(platform)
    is_platform_configured = platform_settings is not None
    if not is_platform_configured:
        print(f"[run_audio] 平台配置里没有 {platform}", file=sys.stderr)
        _report("失败：平台配置缺少 " + platform)
        return 1

    resource_repo = remote_url_for_host(platform_settings["resource_repo"])
    repo_subdir = platform_settings["resource_dir"]
    audio_source = platform_settings["audio_source"]
    flag_value = os.environ.get("BUILD_AUDIO", "").strip().lower()
    is_enabled = flag_value in TRUE_VALUES
    if not is_enabled:
        _report("失败：未勾选 BUILD_AUDIO")
        return 1

    source_banks = list((root / audio_source).rglob("*.bank"))
    has_banks = len(source_banks) > 0
    if not has_banks:
        print(f"[run_audio] 银行目录下没有 bank 文件：{audio_source}", file=sys.stderr)
        _report(f"失败：{audio_source} 下没有 bank 文件")
        return 1

    try:
        git_command = ["git", *github_git_config_args()]
        if os.name == "nt":
            git_command.extend(["-c", "url.https://github.com/.insteadOf=git@github.com:"])
        git_command.extend(["submodule", "update", "--init", "--recursive", *SUBMODULES])
        _run(git_command, root)

        if not TOOL_ENTRY.is_file():
            print(f"[run_audio] 找不到工具入口：{TOOL_ENTRY}", file=sys.stderr)
            _report("失败：找不到 package_audio.py 工具入口")
            return 1

        _run(
            [
                sys.executable,
                str(TOOL_ENTRY),
                "--source",
                audio_source,
                "--repo",
                resource_repo,
                "--repo-dir",
                str(root.parent / repo_subdir),
                "--commit",
                "--push",
            ],
            root,
        )
        upload_handle = None
        should_notify_upload = platform in ("android", "ios", "webgl")
        if should_notify_upload:
            upload_handle = notify_upload(
                BuildPlatform(platform),
                platform_settings,
                root.parent / repo_subdir,
            )
    except subprocess.CalledProcessError as error:
        print(f"[run_audio] 失败：{error}", file=sys.stderr)
        _report("失败：音效打包，原因见控制台")
        return 1
    except (RuntimeError, ToolExecutionError, ValueError) as error:
        print(f"[run_audio] 资源已推送但触发 Upload 失败：{error}", file=sys.stderr)
        _report("失败：音效打包，资源已推送但触发 Upload 失败")
        return 1

    upload_text = "，已触发 Upload" if should_notify_upload and upload_handle is not None else ""
    _report("成功：音效打包" + upload_text)
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        configurable_stream = cast(Any, _stream)
        if hasattr(_stream, "reconfigure"):
            configurable_stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
