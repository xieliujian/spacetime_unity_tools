"""配置打包编排：运行 config 任务并把产物落到输出目录。

本模块把表工具转换器、config 任务、本地 CAS 和落盘串成一条可执行链路。
Jenkins 通过仓库根目录的 package_config.py 调用，也可以直接执行本模块的 main。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.platforms import BuildPlatform
from core.tasks import ArtifactCollection, BuildContext
from release.entries import ResourceVariant
from resource.blob_committer import BlobCommitter
from resource.git_repo import commit_paths, ensure_repo, push
from resource.local_object_store import LocalObjectStore
from resource.model import ResourceBuildInput
from resource.task_service import ResourceBuildService
from resource.tasks.config import ConfigResourceTask, ConfigTransformer
from resource.table_tool import BIN_HEADER, BIN_HEADER_SIZE, TableToolConfigTransformer

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

MANIFEST_NAME = "config_manifest.json"
CRLF = chr(13) + chr(10)
DEFAULT_TABLE_TOOL = Path(__file__).resolve().parents[2].parent / "spacetime_unity_tool_table"


@dataclass(frozen=True, slots=True)
class ConfigPackageResult:
    """一次配置打包的结果摘要。"""

    output_dir: Path
    table_count: int
    row_count: int
    file_count: int
    removed: tuple[str, ...]


def _tree_digest(root: Path) -> str:
    """计算输入目录的确定性摘要，作为资源与 Schema 快照身份。"""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"输入目录不得包含符号链接: {path}")
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _read_previous_files(output_root: Path) -> set[str]:
    """读取上一份清单记录的文件名。"""
    manifest_path = output_root / MANIFEST_NAME
    if not manifest_path.is_file():
        return set()
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()

    names: set[str] = set()
    for item in data.get("files", []):
        name = item.get("name") if isinstance(item, dict) else None
        if isinstance(name, str):
            names.add(name)
    return names


def _prune(
    output_root: Path, current_names: set[str], prune_orphans: bool
) -> tuple[str, ...]:
    """清理本次未生成的文件，默认只处理上一份清单记录过的文件。"""
    targets = _read_previous_files(output_root) - current_names

    if prune_orphans:
        candidates = list(output_root.glob("*.txt")) + list(output_root.glob("*.bytes"))
        for path in candidates:
            if path.name not in current_names:
                targets.add(path.name)

    removed: list[str] = []
    for name in sorted(targets):
        path = output_root / name
        if path.is_file():
            path.unlink()
            removed.append(name)
    return tuple(removed)


def _count_rows(content: bytes) -> int:
    """从 STBL 头部读取数据行数。"""
    if len(content) < BIN_HEADER_SIZE:
        raise ValueError("bytes 小于 STBL 头部长度")
    return int(BIN_HEADER.unpack_from(content, 0)[4])


def package_config(
    input_dir: Path,
    output_dir: Path,
    *,
    table_tool_dir: Path | None = None,
    python_executable: str | None = None,
    platform: BuildPlatform = BuildPlatform.WINDOWS,
    variant: ResourceVariant = ResourceVariant.MAIN,
    emit_debug_text: bool = True,
    prune_orphans: bool = False,
    transformer: ConfigTransformer | None = None,
    work_dir: Path | None = None,
    transformer_version: str = "1",
    write_manifest: bool = False,
) -> ConfigPackageResult:
    """执行一次配置打包，返回产物摘要。

    参数：
        input_dir: 配表 xlsx 目录。
        output_dir: 配置输出目录，对应客户端的 BuildRes/config。
        table_tool_dir: 表工具目录，默认取与 build 工具同级的 spacetime_unity_tool_table。
        python_executable: 调用表工具的 Python 解释器。
        platform/variant: 资源输入身份。
        emit_debug_text: 是否同时输出 txt。
        prune_orphans: 是否删除输出目录中所有非本次产物。
        transformer: 测试可注入的转换器，默认使用表工具。
        work_dir: 本地 CAS 根目录，默认使用临时目录。
        transformer_version: 转换器版本，参与任务计划摘要。
    """
    input_root = input_dir.resolve()
    output_root = output_dir.resolve()
    if not input_root.is_dir():
        raise FileNotFoundError(input_root)

    active_transformer = transformer
    if active_transformer is None:
        tool_dir = (table_tool_dir or DEFAULT_TABLE_TOOL).resolve()
        active_transformer = TableToolConfigTransformer(
            tool_dir, python_executable=python_executable
        )

    snapshot_id = _tree_digest(input_root)
    resource_input = ResourceBuildInput(
        snapshot_id, snapshot_id, platform, variant, "1", None
    )
    context = BuildContext(snapshot_id, "local", snapshot_id, None, 1)

    temporary: tempfile.TemporaryDirectory[str] | None = None
    if work_dir is None:
        temporary = tempfile.TemporaryDirectory(prefix="config_package_")
        work_root = Path(temporary.name)
    else:
        work_root = work_dir.resolve()

    try:
        store = LocalObjectStore(work_root / "cas")
        task = ConfigResourceTask(
            resource_input,
            input_root,
            BlobCommitter(store),
            transformer=active_transformer,
            emit_debug_text=emit_debug_text,
            transformer_version=transformer_version,
        )
        result = ResourceBuildService().build(
            task, context, ArtifactCollection.from_artifacts(())
        )

        output_root.mkdir(parents=True, exist_ok=True)
        files: list[dict[str, object]] = []
        table_count = 0
        row_count = 0
        for artifact in result.result.outputs:
            content = store.read(artifact.blob.locator)
            digest = hashlib.sha256(content).hexdigest()
            if digest != artifact.blob.sha256:
                raise ValueError(f"CAS 产出摘要不一致: {artifact.logical_path}")

            relative = artifact.logical_path.removeprefix("config/")
            target = output_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

            if relative.endswith(".bytes"):
                table_count += 1
                row_count += _count_rows(content)
            files.append(
                {
                    "name": relative,
                    "size": len(content),
                    "sha256": digest,
                    "logical_path": artifact.logical_path,
                }
            )

        current_names = {str(item["name"]) for item in files}
        removed = _prune(output_root, current_names, prune_orphans)

        if write_manifest:
            manifest = {
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "snapshot_id": snapshot_id,
                "table_count": table_count,
                "row_count": row_count,
                "files": sorted(
                    files, key=lambda item: str(item["name"]).encode("utf-8")
                ),
            }
            manifest_path = output_root / MANIFEST_NAME
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    finally:
        if temporary is not None:
            temporary.cleanup()

    return ConfigPackageResult(
        output_dir=output_root,
        table_count=table_count,
        row_count=row_count,
        file_count=len(files),
        removed=removed,
    )


def upload_outputs(
    output_dir: Path,
    file_names: list[str],
    upload_url: str,
    api_key: str,
    version: str,
) -> str:
    """把产物以 multipart 上传到热更服务器，返回响应摘要。"""
    boundary = "----config_package_" + uuid.uuid4().hex
    body = bytearray()

    for file_name in file_names:
        path = output_dir / file_name
        header = (
            f"--{boundary}{CRLF}"
            f'Content-Disposition: form-data; name="files"; filename="{file_name}"{CRLF}'
            f"Content-Type: application/octet-stream{CRLF}{CRLF}"
        )
        body.extend(header.encode("utf-8"))
        body.extend(path.read_bytes())
        body.extend(CRLF.encode("utf-8"))

    if version:
        body.extend(f"--{boundary}{CRLF}".encode("utf-8"))
        body.extend(
            b'Content-Disposition: form-data; name="version"' + CRLF.encode("utf-8")
        )
        body.extend(CRLF.encode("utf-8"))
        body.extend(version.encode("utf-8"))
        body.extend(CRLF.encode("utf-8"))

    body.extend(f"--{boundary}--{CRLF}".encode("utf-8"))

    request = urllib.request.Request(
        upload_url.rstrip("/") + "/api/upload",
        data=bytes(body),
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "X-API-Key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise OSError(f"上传失败 HTTP {error.code}：{detail}") from error


def _parse_platform(value: str) -> BuildPlatform:
    """把命令行平台名转成 BuildPlatform。"""
    normalized = value.strip().lower()
    for platform in BuildPlatform:
        if platform.value == normalized:
            return platform
    raise ValueError(f"不支持的平台: {value}")


def main(argv: list[str] | None = None) -> int:
    """命令行入口，返回进程退出码。"""
    parser = argparse.ArgumentParser(description="配置打包：xlsx 转 txt/bytes 并写清单")
    parser.add_argument("--input", required=True, help="配表 xlsx 目录")
    parser.add_argument("--output", default="", help="配置输出目录；使用 --repo 时可省略")
    parser.add_argument("--repo", default="", help="资源仓库地址或本地路径，打包前先拉取")
    parser.add_argument("--repo-dir", default="resource_repo", help="资源仓库工作目录")
    parser.add_argument("--repo-subdir", default="config", help="配置在资源仓库中的子目录")
    parser.add_argument("--branch", default="main", help="资源仓库分支")
    parser.add_argument("--commit", action="store_true", help="打包后提交资源仓库")
    parser.add_argument("--commit-message", default="", help="提交说明，留空使用默认说明")
    parser.add_argument("--push", action="store_true", help="提交后推送到资源仓库远端")
    parser.add_argument("--table-tool", default="", help="表工具目录，默认取同级 spacetime_unity_tool_table")
    parser.add_argument("--python", default="", help="调用表工具的 Python 解释器")
    parser.add_argument(
        "--platform", default="windows", choices=["windows", "android", "ios", "webgl"]
    )
    parser.add_argument("--no-text", action="store_true", help="只输出 bytes，不输出 txt")
    parser.add_argument(
        "--prune-orphans", action="store_true", help="删除输出目录中非本次产物的 txt 与 bytes"
    )
    parser.add_argument("--work-dir", default="", help="本地 CAS 根目录，默认临时目录")
    parser.add_argument(
        "--write-manifest", action="store_true", help="额外写出 config_manifest.json"
    )
    parser.add_argument(
        "--upload-url", default="", help="热更服务器地址，例如 http://127.0.0.1:8080"
    )
    parser.add_argument("--api-key", default="", help="上传接口要求的 X-API-Key")
    parser.add_argument("--upload-version", default="", help="上传版本号，留空由服务器递增")
    args = parser.parse_args(argv)

    if args.upload_url and not args.api_key:
        print("[config_package] 指定 --upload-url 时必须同时提供 --api-key", file=sys.stderr)
        return 1

    if args.commit and not args.repo:
        print("[config_package] --commit 需要同时提供 --repo", file=sys.stderr)
        return 1
    if not args.repo and not args.output:
        print("[config_package] 必须提供 --output 或 --repo", file=sys.stderr)
        return 1

    try:
        repo_dir: Path | None = None
        if args.repo:
            repo_dir = Path(args.repo_dir).resolve()
            ensure_repo(args.repo, repo_dir, args.branch)
            output_path = (repo_dir / args.repo_subdir).resolve()
            output_path.relative_to(repo_dir)
            print(f"[config_package] 资源仓库={repo_dir} 分支={args.branch}")
        else:
            output_path = Path(args.output)

        result = package_config(
            Path(args.input),
            output_path,
            table_tool_dir=Path(args.table_tool) if args.table_tool else None,
            python_executable=args.python or None,
            platform=_parse_platform(args.platform),
            emit_debug_text=not args.no_text,
            prune_orphans=args.prune_orphans,
            work_dir=Path(args.work_dir) if args.work_dir else None,
            write_manifest=args.write_manifest,
        )

        if args.commit and repo_dir is not None:
            relative = output_path.relative_to(repo_dir).as_posix()
            message = args.commit_message or (
                "[配置] 更新配表产物 " + datetime.now().strftime("%Y-%m-%d %H:%M")
            )
            changed = commit_paths(repo_dir, [relative], message)
            print(f"[config_package] 资源提交={'已提交' if changed else '无改动'}")
            if changed and args.push:
                push(repo_dir, args.branch)
                print("[config_package] 资源仓库已推送")

        if args.upload_url:
            upload_files = sorted(
                path.name
                for pattern in ("*.txt", "*.bytes")
                for path in result.output_dir.glob(pattern)
            )
            if (result.output_dir / MANIFEST_NAME).is_file():
                upload_files.append(MANIFEST_NAME)
            response = upload_outputs(
                result.output_dir,
                upload_files,
                args.upload_url,
                args.api_key,
                args.upload_version,
            )
            print(
                f"[config_package] 上传={args.upload_url} 文件={len(upload_files)} "
                f"响应={response[:200]}"
            )
    except Exception as error:  # noqa: BLE001 - CLI 边界统一转退出码
        print(f"[config_package] 失败：{error}", file=sys.stderr)
        return 1

    print(
        f"[config_package] 表={result.table_count} 行={result.row_count} "
        f"文件={result.file_count} 清理={len(result.removed)}"
    )
    print(f"[config_package] 输出={result.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

