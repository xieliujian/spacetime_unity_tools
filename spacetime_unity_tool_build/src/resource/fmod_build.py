"""FMOD Studio 工程命令行构建。

本模块调用外部安装的 FMOD Studio 命令行工具，把 ``client/art/fmod`` 下的工程构建成
各平台的银行产物（默认 ``Desktop``、``Mobile``、``WebGL``，其中 WebGL 平台输出到
``Build/Web``）。模块只负责定位工具、拼装命令行和转发退出码，不修改资源仓库、不提交
Git，也不在导入时执行任何外部副作用。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PROJECT = "client/art/fmod/default/spacetime_game_template.fspro"
DEFAULT_PLATFORMS: tuple[str, ...] = ("Desktop", "Mobile", "WebGL")
FMOD_EXE_ENV = "FMOD_STUDIO_CLI"
FMOD_STUDIO_VERSION = "2.03.11"
SEARCH_EXE_NAMES: tuple[str, ...] = ("fmodstudiocl", "fmodstudiocl.exe", "fmodstudio", "fmodstudio.exe")


class FmodStudioNotFoundError(RuntimeError):
    """找不到可用的 FMOD Studio 命令行可执行文件。"""


@dataclass(frozen=True, slots=True)
class FmodBuildRequest:
    """一次 FMOD Studio 工程构建的固定输入。"""

    project: Path
    platforms: tuple[str, ...] = DEFAULT_PLATFORMS
    banks: tuple[str, ...] = ()
    diagnostic: bool = False
    ignore_warnings: bool = False
    log_dir: Path | None = None
    fmod_exe: Path | None = None
    dry_run: bool = False


@dataclass(frozen=True, slots=True)
class FmodBuildResult:
    """一次 FMOD Studio 工程构建的结果摘要。"""

    command: tuple[str, ...]
    exit_code: int
    dry_run: bool

    @property
    def succeeded(self) -> bool:
        """是否构建成功；演练模式不启动进程，视为成功。"""
        return self.dry_run or self.exit_code == 0


def split_csv(value: str) -> tuple[str, ...]:
    """把逗号分隔的参数拆成去掉首尾空白与空项的有序元组。"""
    items = (item.strip() for item in value.split(","))
    return tuple(item for item in items if item)


def default_exe_candidates() -> tuple[Path, ...]:
    """给出当前平台 FMOD Studio 2.03.11 命令行工具的常见安装路径。"""
    if os.name == "nt":
        roots = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))
        candidates: list[Path] = []
        for root in roots:
            if not root:
                continue
            studio_dir = Path(root) / "FMOD SoundSystem" / f"FMOD Studio {FMOD_STUDIO_VERSION}"
            candidates.extend((studio_dir / "fmodstudiocl.exe", studio_dir / "fmodstudio.exe"))
        # 本机曾把 FMOD Studio 安装在 D 盘，这里保留该盘默认目录作为兜底候选。
        d_drive_dir = Path("D:/Program Files/FMOD SoundSystem") / f"FMOD Studio {FMOD_STUDIO_VERSION}"
        candidates.extend((d_drive_dir / "fmodstudiocl.exe", d_drive_dir / "fmodstudio.exe"))
        return tuple(candidates)
    mac_dir = Path(f"/Applications/FMOD Studio {FMOD_STUDIO_VERSION}/FMOD Studio.app/Contents/MacOS")
    return (mac_dir / "fmodstudio",)


def resolve_fmod_exe(explicit: Path | None) -> Path:
    """按显式路径、环境变量、PATH、默认安装目录的顺序定位 FMOD Studio 命令行。"""
    if explicit is not None:
        if explicit.is_file():
            return explicit
        raise FmodStudioNotFoundError(f"指定的 FMOD Studio 命令行不存在：{explicit}")
    env_value = os.environ.get(FMOD_EXE_ENV, "").strip()
    if env_value:
        env_path = Path(env_value)
        if env_path.is_file():
            return env_path
        raise FmodStudioNotFoundError(f"环境变量 {FMOD_EXE_ENV} 指向的文件不存在：{env_path}")
    for name in SEARCH_EXE_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    for candidate in default_exe_candidates():
        if candidate.is_file():
            return candidate
    raise FmodStudioNotFoundError(
        f"找不到 FMOD Studio 命令行工具，请安装 FMOD Studio {FMOD_STUDIO_VERSION}，"
        f"或通过 --fmod-exe / 环境变量 {FMOD_EXE_ENV} 指定 fmodstudiocl 路径"
    )


def build_command(exe: Path, request: FmodBuildRequest) -> tuple[str, ...]:
    """拼装 FMOD Studio 命令行参数，工程路径固定放在最后。"""
    command: list[str] = [str(exe), "-build"]
    if request.banks:
        command.extend(["-banks", ",".join(request.banks)])
    if request.platforms:
        command.extend(["-platforms", ",".join(request.platforms)])
    if request.diagnostic:
        command.append("-diagnostic")
    if request.ignore_warnings:
        command.append("-ignore-warnings")
    if request.log_dir is not None:
        command.extend(["-log-dir", str(request.log_dir)])
    command.append(str(request.project))
    return tuple(command)


def build_fmod_project(request: FmodBuildRequest) -> FmodBuildResult:
    """执行一次 FMOD Studio 命令行构建并返回命令与退出码。

    工程文件不存在时抛出 ``FileNotFoundError``；找不到 FMOD Studio 命令行时抛出
    ``FmodStudioNotFoundError``；真实构建会启动外部进程并沿用其退出码。
    """
    project = request.project
    if not project.is_file():
        raise FileNotFoundError(f"FMOD 工程文件不存在：{project}")
    exe = resolve_fmod_exe(request.fmod_exe)
    command = build_command(exe, request)
    print("[build_fmod] 命令：" + " ".join(command), flush=True)
    if request.dry_run:
        return FmodBuildResult(command=command, exit_code=0, dry_run=True)
    completed = subprocess.run(list(command), check=False)
    return FmodBuildResult(command=command, exit_code=int(completed.returncode), dry_run=False)


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器，默认构建 Desktop、Mobile、WebGL 三个平台。"""
    parser = argparse.ArgumentParser(description="FMOD Studio 工程命令行构建")
    parser.add_argument("--project", default=DEFAULT_PROJECT, help="FMOD 工程 .fspro 路径")
    parser.add_argument(
        "--platforms",
        default=",".join(DEFAULT_PLATFORMS),
        help="逗号分隔的目标平台，留空表示构建工程内的全部平台",
    )
    parser.add_argument("--banks", default="", help="逗号分隔的银行名，留空表示构建全部银行")
    parser.add_argument("--fmod-exe", default="", help="FMOD Studio 命令行可执行文件路径，留空自动探测")
    parser.add_argument("--log-dir", default="", help="FMOD 构建日志目录，留空使用 FMOD 默认位置")
    parser.add_argument("--diagnostic", action="store_true", help="构建前执行 FMOD 工程校验")
    parser.add_argument("--ignore-warnings", action="store_true", help="存在警告时仍然继续构建")
    parser.add_argument("--dry-run", action="store_true", help="只打印命令行，不执行真实构建")
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令行入口：解析参数并执行 FMOD Studio 构建，返回进程退出码。"""
    args = build_parser().parse_args(argv)
    log_dir_value = str(args.log_dir).strip()
    fmod_exe_value = str(args.fmod_exe).strip()
    request = FmodBuildRequest(
        project=Path(str(args.project)),
        platforms=split_csv(str(args.platforms)),
        banks=split_csv(str(args.banks)),
        diagnostic=bool(args.diagnostic),
        ignore_warnings=bool(args.ignore_warnings),
        log_dir=Path(log_dir_value) if log_dir_value else None,
        fmod_exe=Path(fmod_exe_value) if fmod_exe_value else None,
        dry_run=bool(args.dry_run),
    )
    try:
        result = build_fmod_project(request)
    except (FmodStudioNotFoundError, FileNotFoundError, OSError) as error:
        print(f"[build_fmod] 失败：{error}", file=sys.stderr)
        return 1
    if result.dry_run:
        print("[build_fmod] 仅演练，未执行构建")
        return 0
    if not result.succeeded:
        print(f"[build_fmod] 构建失败，退出码 {result.exit_code}", file=sys.stderr)
        return result.exit_code or 1
    print("[build_fmod] 构建完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
