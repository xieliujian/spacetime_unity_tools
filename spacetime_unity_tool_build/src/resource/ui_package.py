"""UI 打包编排：调用 Unity batchmode 生成 UI AssetBundle，并提交资源仓库。

Python 负责编排与提交，真正的 AssetBundle 生成由 Unity 编辑器批处理完成。
"""

from __future__ import annotations

import argparse
import os
import re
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

EXECUTE_METHOD = "ST.Core.Builder.Build"
UI_LOG_SUFFIX = "_other_ui.log"
DEFAULT_COMMIT_MESSAGE = "[UI] 更新 UI 打包产物"
LOG_KEEP_COUNT = 25
TEXTURE_PACKER_RELATIVE = "tools/texturepacker/win/TexturePacker.exe"
ATLAS_OUTPUT_DIR = "Assets/UI/Atlas"
ATLAS_SOURCE_GLOB = "Assets/UI/*/Atlas"
UI_ASSET_DIR = Path("Assets/UI")
UI_ART_PROJECT = Path("client/art/ui")
MAX_ATLAS_SIZE = 1024
UI_COMMIT_PATHS = ("ui", "assetbundledb_ui.txt")
NON_UI_OUTPUT_PATHS = (
    "depend",
    "builds.txt",
    "assetbundledb_scene.txt",
    "assetbundledb_other.txt",
    "assetbundledb_character.txt",
    "assetbundledb_particle.txt",
)
TPSHEET_BORDER_FORMAT = "40300"
SPRITE_BORDER_PATTERN = re.compile(
    r"spriteBorder: \{x: (-?[\d.]+), y: (-?[\d.]+), z: (-?[\d.]+), w: (-?[\d.]+)\}"
)
SPRITE_PIVOT_PATTERN = re.compile(r"spritePivot: \{x: (-?[\d.]+), y: (-?[\d.]+)\}")

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


@dataclass(frozen=True, slots=True)
class UIPackageResult:
    """一次 UI 打包的结果摘要。"""

    output_dir: Path
    committed: bool
    pushed: bool


@dataclass(frozen=True, slots=True)
class SpriteLayout:
    """源贴图的 pivot 与九宫格边框。"""

    pivot_x: float
    pivot_y: float
    left: float
    bottom: float
    right: float
    top: float


def parse_sprite_layout(meta_path: Path) -> SpriteLayout:
    """从源贴图 meta 读取 pivot 与九宫格边框，缺失时使用居中与无边框。"""
    text = meta_path.read_text(encoding="utf-8", errors="ignore")
    pivot_match = SPRITE_PIVOT_PATTERN.search(text)
    border_match = SPRITE_BORDER_PATTERN.search(text)

    pivot_x = 0.5
    pivot_y = 0.5
    if pivot_match:
        pivot_x = float(pivot_match.group(1))
        pivot_y = float(pivot_match.group(2))

    left = 0.0
    bottom = 0.0
    right = 0.0
    top = 0.0
    if border_match:
        left = float(border_match.group(1))
        bottom = float(border_match.group(2))
        right = float(border_match.group(3))
        top = float(border_match.group(4))

    layout = SpriteLayout(pivot_x, pivot_y, left, bottom, right, top)
    return layout


def format_number(value: float) -> str:
    """把数值写成不带多余小数位的文本。"""
    text = f"{value:g}"
    return text


def patch_tpsheet(data_path: Path, source_dir: Path) -> None:
    """把源贴图的 pivot 与九宫格边框写入 tpsheet，供 Unity 导入器读取。"""
    layouts: dict[str, SpriteLayout] = {}
    for png_path in sorted(source_dir.glob("*.png")):
        meta_path = png_path.with_suffix(".png.meta")
        if not meta_path.is_file():
            continue
        layouts[png_path.stem] = parse_sprite_layout(meta_path)

    if not data_path.is_file():
        return

    lines = data_path.read_text(encoding="utf-8").splitlines()
    output: list[str] = []
    is_format_written = False
    for line in lines:
        stripped = line.strip()
        has_content = bool(stripped)
        is_comment = stripped.startswith("#") or stripped.startswith(":")
        is_data_line = has_content and not is_comment
        if is_data_line and not is_format_written:
            output.append(":format=" + TPSHEET_BORDER_FORMAT)
            output.append(":pivotpoints=enabled")
            output.append(":borders=enabled")
            is_format_written = True

        is_managed_header = (
            stripped.startswith(":format=")
            or stripped.startswith(":pivotpoints=")
            or stripped.startswith(":borders=")
        )
        if is_managed_header:
            continue

        if not is_data_line:
            output.append(line)
            continue

        fields = [field.strip() for field in line.split(";")]
        if len(fields) < 7:
            output.append(line)
            continue

        name = fields[0]
        layout = layouts.get(name)
        if layout is None:
            fields[5] = "0.5"
            fields[6] = "0.5"
        else:
            fields[5] = format_number(layout.pivot_x)
            fields[6] = format_number(layout.pivot_y)

        left = 0.0
        bottom = 0.0
        right = 0.0
        top = 0.0
        if layout is not None:
            left = layout.left
            bottom = layout.bottom
            right = layout.right
            top = layout.top

        patched_fields = fields[:7]
        patched_fields.append(format_number(left))
        patched_fields.append(format_number(right))
        patched_fields.append(format_number(top))
        patched_fields.append(format_number(bottom))
        output.append(";".join(patched_fields))

    if not is_format_written:
        return

    new_text = "\n".join(output) + "\n"
    old_text = data_path.read_text(encoding="utf-8")
    if old_text == new_text:
        return

    data_path.write_text(new_text, encoding="utf-8", newline="\n")


def resolve_texture_packer() -> Path | None:
    """定位 TexturePacker：优先环境变量，其次工具仓库内置副本。"""
    explicit = os.environ.get("TEXTURE_PACKER_EXE", "").strip()
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return candidate

    builtin = Path(__file__).resolve().parents[2] / TEXTURE_PACKER_RELATIVE
    is_builtin_exists = builtin.is_file()
    if is_builtin_exists:
        return builtin
    return None


def pack_atlases(project_dir: Path, texture_packer: Path | None) -> int:
    """按面板目录逐个打图集，输出到 Assets/UI/Atlas。"""
    sources = [path for path in sorted(project_dir.glob(ATLAS_SOURCE_GLOB))
               if path.is_dir() and any(path.glob("*.png"))]
    if not sources:
        return 0

    if texture_packer is None:
        print("[package_ui] 未找到 TexturePacker，跳过图集打包")
        return 0

    output_dir = project_dir / ATLAS_OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    packed_count = 0
    for source in sources:
        panel_name = source.parent.name
        sheet_path = output_dir / (panel_name + ".png")
        data_path = output_dir / (panel_name + ".tpsheet")
        command = [
            str(texture_packer),
            "--texture-format", "png",
            "--format", "unity-texture2d",
            "--disable-rotation",
            "--algorithm", "MaxRects",
            "--maxrects-heuristics", "Best",
            "--trim-mode", "None",
            "--pack-mode", "Best",
            "--padding", "1",
            "--max-width", str(MAX_ATLAS_SIZE),
            "--max-height", str(MAX_ATLAS_SIZE),
            str(source),
            "--sheet", str(sheet_path),
            "--data", str(data_path),
        ]
        print("[package_ui] 打图集：" + panel_name)
        subprocess.run(command, check=True)
        patch_tpsheet(data_path, source)
        packed_count += 1
    return packed_count


def list_clean_prefabs(project_dir: Path) -> list[str]:
    """列出当前工作区里没有改动的 prefab，构建后只还原这些。"""
    listed = subprocess.run(
        ["git", "-C", str(project_dir), "ls-files", "--", "Assets/UI"],
        capture_output=True,
        text=True,
        check=False,
    )
    if listed.returncode != 0:
        return []

    clean_paths: list[str] = []
    for path in listed.stdout.splitlines():
        is_prefab = path.endswith(".prefab")
        if not is_prefab:
            continue
        status = subprocess.run(
            ["git", "-C", str(project_dir), "status", "--porcelain", "--", path],
            capture_output=True,
            text=True,
            check=False,
        )
        is_clean = status.returncode == 0 and status.stdout.strip() == ""
        if is_clean:
            clean_paths.append(path)
    return clean_paths


def restore_prefabs(project_dir: Path, paths: list[str]) -> None:
    """把构建期间就地修改的 prefab 还原。"""
    if not paths:
        return
    subprocess.run(
        ["git", "-C", str(project_dir), "checkout", "--", *paths],
        check=False,
    )
    print(f"[package_ui] 已还原 prefab {len(paths)} 个")


def restore_build_artifacts(repo_dir: Path) -> None:
    """还原 UI 任务不提交的构建产物，避免覆盖 Shader 任务或其他资源库。"""
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), "checkout", "--", *NON_UI_OUTPUT_PATHS],
        capture_output=True,
        check=False,
    )
    is_restored = completed.returncode == 0
    if is_restored:
        print("[package_ui] 已还原非 UI 产物")


def resolve_repo_root(project_dir: Path) -> Path | None:
    """从工程目录向上查找模板仓库根目录：包含 client/art/ui/Assets/UI。"""
    for candidate in (project_dir, *project_dir.parents):
        has_ui_assets = (candidate / UI_ART_PROJECT / UI_ASSET_DIR).is_dir()
        if has_ui_assets:
            return candidate
    return None


def resolve_prefab_git_dir(project_dir: Path) -> Path:
    """UI prefab 实际存放在 art/ui 工程，构建期改动的还原走那边的仓库。"""
    repo_root = resolve_repo_root(project_dir)
    if repo_root is None:
        return project_dir

    art_project = repo_root / UI_ART_PROJECT
    is_art_project = (art_project / UI_ASSET_DIR).is_dir()
    if not is_art_project:
        return project_dir
    return art_project


def ensure_ui_link(project_dir: Path) -> None:
    """模板工程的 Assets/UI 是指向 art/ui 的外链，全新检出后需要先补上。"""
    link_path = project_dir / UI_ASSET_DIR
    is_link_exists = link_path.exists()
    if is_link_exists:
        return

    repo_root = resolve_repo_root(project_dir)
    if repo_root is None:
        print(f"[package_ui] 未找到 art/ui 工程，跳过 UI 外链：{link_path}")
        return

    target = (repo_root / UI_ART_PROJECT / UI_ASSET_DIR).resolve()
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    is_created = link_path.exists()
    if not is_created:
        detail = (completed.stdout or "") + (completed.stderr or "")
        raise RuntimeError(f"创建 UI 外链失败：{link_path} -> {target} {detail}")
    print(f"[package_ui] 已创建 UI 外链：{link_path} -> {target}")


def build_unity_command(
    unity_exe: Path,
    project_dir: Path,
    output_dir: Path,
    platform: str,
    log_file: Path,
) -> list[str]:
    """构造 UI 打包的 Unity 批处理命令。"""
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
        EXECUTE_METHOD,
        "-logFile",
        str(log_file),
        "-BUILD_UI",
        "BUILD_TARGET_NAME=" + resolve_platform(platform),
        "RES_OUT_PUT_DIR_PATH=" + str(output_dir),
    ]
    return command


def package_ui(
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
) -> UIPackageResult:
    """运行 Unity UI 打包，并按需提交资源仓库。"""
    active_unity = unity_exe or Path(os.environ.get("UNITY_EXE", DEFAULT_UNITY_EXE))
    project_root = project_dir.resolve()

    log_root = resolve_log_root(log_dir)
    log_root.mkdir(parents=True, exist_ok=True)
    rotate_logs(log_root, UI_LOG_SUFFIX, LOG_KEEP_COUNT)
    log_file = log_root / build_log_name(UI_LOG_SUFFIX)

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
    ensure_ui_link(project_root)
    prefab_git_dir = resolve_prefab_git_dir(project_root)
    clean_prefabs = list_clean_prefabs(prefab_git_dir)
    pack_atlases(project_root, resolve_texture_packer())

    command = build_unity_command(active_unity, project_root, target_output, platform, log_file)
    print("[package_ui] " + " ".join(command))
    print(f"[package_ui] Unity 日志={log_file}")

    try:
        completed = subprocess.run(command, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Unity UI 打包超时") from error
    finally:
        restore_prefabs(prefab_git_dir, clean_prefabs)

    if completed.returncode != 0:
        print_log_tail(log_file)
        raise RuntimeError(
            f"Unity UI 打包失败，退出码 {completed.returncode}，日志 {log_file}"
        )

    print_bundle_sizes(log_file)

    if active_repo_dir is not None:
        restore_build_artifacts(active_repo_dir)

    committed = False
    pushed = False
    if commit:
        if active_repo_dir is None:
            raise ValueError("提交资源仓库需要同时提供 repo")
        message = commit_message or DEFAULT_COMMIT_MESSAGE
        committed = commit_paths(active_repo_dir, list(UI_COMMIT_PATHS), message)
        print(f"[package_ui] 资源提交={'已提交' if committed else '无改动'}")
        if committed and push_remote:
            push(active_repo_dir, branch)
            pushed = True
            print("[package_ui] 资源仓库已推送")

    return UIPackageResult(target_output, committed, pushed)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="UI 打包：Unity batchmode + 资源提交")
    parser.add_argument("--project", required=True, help="UI 的 Unity 工程目录")
    parser.add_argument("--unity", default="", help="Unity 可执行文件，默认读 UNITY_EXE 或内置路径")
    parser.add_argument("--platform", default="windows", choices=["windows", "android", "ios"])
    parser.add_argument("--output", default="", help="输出目录；使用 --repo 时可省略")
    parser.add_argument("--repo", default="", help="资源仓库地址或本地路径")
    parser.add_argument("--repo-dir", default="BuildRes", help="资源仓库工作目录")
    parser.add_argument("--branch", default="main", help="资源仓库分支")
    parser.add_argument("--commit", action="store_true", help="打包后提交资源仓库")
    parser.add_argument("--push", action="store_true", help="提交后推送资源仓库")
    parser.add_argument("--commit-message", default="", help="提交说明")
    parser.add_argument("--timeout", type=float, default=3600.0, help="Unity 超时秒数")
    parser.add_argument("--log-dir", default="", help="Unity 日志目录，默认 WORKSPACE/log")
    args = parser.parse_args(argv)

    try:
        result = package_ui(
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
        print(f"[package_ui] 失败：{error}", file=sys.stderr)
        return 1

    print(f"[package_ui] 输出={result.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
