"""Jenkins 音效打包入口：更新子模块后把 FMOD 银行同步到资源仓库。

Jenkins 构建步骤：

    git -c url.https://github.com/.insteadOf=git@github.com: submodule update --init --recursive client/spacetime_unity_tools client/spacetime_unity_packages
    python client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_audio.py

由 BUILD_AUDIO 参数决定是否执行。RES_PLATFORM 决定银行来源与资源仓库：
windows 用 client/art/fmod 和 res_standalone，android 用 Build/Android 和 res_android。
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
TOOL_ENTRY = MODULE_DIR.parent / "package_audio.py"
RESOURCE_REPOS = {
    "windows": "https://github.com/xieliujian/spacetime_game_template_res_standalone.git",
    "android": "https://github.com/xieliujian/spacetime_game_template_res_android.git",
}
REPO_SUBDIRS = {
    "windows": "BuildRes",
    "android": "BuildRes_android",
}
AUDIO_SOURCES = {
    "windows": "client/art/fmod",
    "android": "client/art/fmod/default/Build/Android",
}
DEFAULT_PLATFORM = "windows"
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

    platform = os.environ.get("RES_PLATFORM", DEFAULT_PLATFORM).strip().lower()
    resource_repo = RESOURCE_REPOS.get(platform)
    is_platform_known = resource_repo is not None
    if not is_platform_known:
        print(f"[run_audio] 未知资源平台：{platform}", file=sys.stderr)
        _report("失败：未知资源平台 " + platform)
        return 1

    repo_subdir = REPO_SUBDIRS[platform]
    audio_source = AUDIO_SOURCES[platform]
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
    except subprocess.CalledProcessError as error:
        print(f"[run_audio] 失败：{error}", file=sys.stderr)
        _report("失败：音效打包，原因见控制台")
        return 1

    _report("成功：音效打包")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
