"""资源打包编排入口：按参数运行配置与 Shader 打包。

Jenkins 通过布尔参数 BUILD_CONFIG、BUILD_SHADER 选择任务，Python 只做入口与顺序编排，
具体打包仍由 package_config.py 与 package_shader.py 完成。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from resource.shader_package import DEFAULT_SHADER_CONTAINER_OUTPUT_ROOT

TOOL_DIR = Path(__file__).resolve().parents[2]
TRUE_VALUES = {"1", "true", "yes", "on"}

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


def _env_flag(name: str) -> bool:
    """读取 Jenkins 布尔参数。"""
    value = os.environ.get(name, "")
    is_enabled = value.strip().lower() in TRUE_VALUES
    return is_enabled


def _should_clear_shader_cache(explicit: bool) -> bool:
    """Jenkins 上默认清理 Shader 缓存，显式要求保留时除外。"""
    if explicit:
        return True
    keep_cache = os.environ.get("BUILD_SHADER_KEEP_CACHE", "").strip().lower() in TRUE_VALUES
    is_jenkins = bool(os.environ.get("BUILD_NUMBER", "").strip())
    should_clear = is_jenkins and not keep_cache
    return should_clear


def resolve_tasks(
    config_flag: bool, shader_flag: bool, ui_flag: bool
) -> tuple[bool, bool, bool]:
    """合并命令行开关与环境变量，返回要执行的配置、Shader 与 UI 任务。"""
    should_build_config = config_flag or _env_flag("BUILD_CONFIG")
    should_build_shader = shader_flag or _env_flag("BUILD_SHADER")
    should_build_ui = ui_flag or _env_flag("BUILD_UI")
    return should_build_config, should_build_shader, should_build_ui


def _run(script: Path, arguments: list[str]) -> None:
    """执行一个打包脚本，失败时抛出异常。"""
    command = [sys.executable, str(script), *arguments]
    print("[package_res] " + " ".join(command))
    subprocess.run(command, check=True)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="资源打包：按参数运行配置与 Shader")
    parser.add_argument("--config", action="store_true", help="打包配表")
    parser.add_argument("--shader", action="store_true", help="打包 Shader")
    parser.add_argument("--ui", action="store_true", help="打包 UI")
    parser.add_argument("--ui-project", default="client/art/ui", help="UI 的 Unity 工程目录")
    parser.add_argument("--input", default="design/table", help="配表目录")
    parser.add_argument("--project", default="client/project", help="Unity 工程目录")
    parser.add_argument(
        "--platform", default="windows", choices=["windows", "android", "ios", "webgl"]
    )
    parser.add_argument("--repo", default="", help="资源仓库地址")
    parser.add_argument("--repo-dir", default="BuildRes", help="资源仓库工作目录")
    parser.add_argument("--output", default="", help="不提交资源仓库时的输出根目录")
    parser.add_argument("--branch", default="main", help="资源仓库分支")
    parser.add_argument("--commit", action="store_true", help="提交资源仓库")
    parser.add_argument("--push", action="store_true", help="推送资源仓库")
    parser.add_argument("--clear-cache", action="store_true", help="Shader 打包前清空 Unity 缓存")
    parser.add_argument(
        "--shader-container-root",
        default=DEFAULT_SHADER_CONTAINER_OUTPUT_ROOT,
        help="project 内 ShaderContainer 输出根目录，必须是 Assets 下的路径",
    )
    args = parser.parse_args(argv)

    should_build_config, should_build_shader, should_build_ui = resolve_tasks(
        args.config, args.shader, args.ui
    )
    if not should_build_config and not should_build_shader and not should_build_ui:
        print(
            "[package_res] 未选择任务：BUILD_CONFIG、BUILD_SHADER 与 BUILD_UI 都是 false",
            file=sys.stderr,
        )
        return 1

    shared: list[str] = ["--branch", args.branch]
    if args.repo:
        shared.extend(["--repo", args.repo, "--repo-dir", args.repo_dir])
    elif not args.output:
        print("[package_res] 必须提供 --repo 或 --output", file=sys.stderr)
        return 1
    if args.commit:
        shared.append("--commit")
    if args.push:
        shared.append("--push")

    try:
        if should_build_config:
            print("[package_res] stage=config")
            config_output: list[str] = []
            if not args.repo:
                config_output.extend(["--output", str(Path(args.output) / "config")])
            _run(
                TOOL_DIR / "package_config.py",
                [
                    "--input",
                    args.input,
                    "--platform",
                    args.platform,
                    *config_output,
                    *shared,
                ],
            )

        if should_build_shader:
            print("[package_res] stage=shader")
            shader_args = [
                "--project",
                args.project,
                "--platform",
                args.platform,
                "--shader-container-root",
                args.shader_container_root,
                *shared,
            ]
            if not args.repo:
                shader_args.extend(["--output", args.output])
            if _should_clear_shader_cache(args.clear_cache):
                shader_args.append("--clear-cache")
            _run(TOOL_DIR / "package_shader.py", shader_args)

        if should_build_ui:
            print("[package_res] stage=ui")
            ui_output: list[str] = []
            if not args.repo:
                ui_output.extend(["--output", args.output])
            _run(
                TOOL_DIR / "package_ui.py",
                [
                    "--project",
                    args.ui_project,
                    "--platform",
                    args.platform,
                    *ui_output,
                    *shared,
                ],
            )
    except subprocess.CalledProcessError as error:
        print(f"[package_res] 子任务失败：{error}", file=sys.stderr)
        return 1

    print("[package_res] 完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

