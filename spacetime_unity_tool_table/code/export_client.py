#!/usr/bin/env python3
"""客户端一键导表脚本。

按现有 main.py 的导出能力生成客户端 txt、STBL 二进制和 C# 表代码，
然后把数据按运行时约定复制到 BuildRes/config：
- txt 保持 .txt
- bin 重命名为 .bytes

复制前会校验 txt 与 bytes 成对、BOM、STBL 头部以及行列数一致性。
复制后写出 config_manifest.json，并按上一份清单清理本次未生成的文件。
本地开发和 Jenkins 都调用本脚本，保证输出目录一致。
指定 --upload-url 时，再把本次产物上传到本地热更服务器（默认端口 8080）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
MAIN_SCRIPT = SCRIPT_DIR / "main.py"

MANIFEST_NAME = "config_manifest.json"
TXT_BOM = b"\xef\xbb\xbf"
BIN_MAGIC = b"STBL"
BIN_VERSION = 1
BIN_HEADER_SIZE = 32
# magic(4s) version(H) flags(H) fieldCount(H) rowCount(I) schemaOffset(I) dataOffset(I)
BIN_HEADER = struct.Struct("<4sHHHIII")
JENKINS_ENV_KEYS = ("JOB_NAME", "BUILD_NUMBER", "BUILD_TAG", "GIT_COMMIT")

EXIT_INPUT_MISSING = 1
EXIT_EXPORT_FAILED = 2
EXIT_VALIDATE_FAILED = 3
EXIT_IO_FAILED = 4
EXIT_UPLOAD_FAILED = 5


class TableOutputError(Exception):
    """表产物校验失败。"""


def run_command(command: list[str]) -> None:
    """执行子进程命令，失败时抛出异常。"""
    print("[export_client] " + " ".join(command))
    subprocess.run(command, check=True)


def export_data(input_path: Path, temp_dir: Path, output_name: str, data_format: str) -> Path:
    """调用 main.py 导出一种数据格式，返回目标目录下的 client 子目录。"""
    output_root = temp_dir / output_name
    command = [
        sys.executable,
        str(MAIN_SCRIPT),
        "-i",
        str(input_path),
        "-o",
        str(output_root),
        "-f",
        data_format,
        "-t",
        "client",
    ]
    run_command(command)
    return output_root / "client"


def export_code(input_path: Path, code_output: Path) -> None:
    """调用 main.py 生成 C# 表代码。"""
    code_output.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        str(MAIN_SCRIPT),
        "-i",
        str(input_path),
        "-f",
        "code",
        "--csharp-out",
        str(code_output),
    ]
    run_command(command)


def stage_outputs(text_dir: Path, binary_dir: Path, staging_dir: Path) -> None:
    """把 txt 与 bin 汇总到同一目录，bin 按运行时约定改名为 bytes。"""
    staging_dir.mkdir(parents=True, exist_ok=True)

    for source_file in sorted(text_dir.glob("*.txt")):
        shutil.copy2(source_file, staging_dir / source_file.name)

    for source_file in sorted(binary_dir.glob("*.bin")):
        shutil.copy2(source_file, staging_dir / f"{source_file.stem}.bytes")


def read_txt_header(path: Path) -> tuple[list[str], int]:
    """读取 txt 的字段名与数据行数，校验 UTF-8 BOM 与三行表头。"""
    raw = path.read_bytes()
    if not raw.startswith(TXT_BOM):
        raise TableOutputError(f"{path.name} 缺少 UTF-8 BOM")

    text = raw[len(TXT_BOM):].decode("utf-8")
    lines = text.split("\r\n")
    if lines and lines[-1] == "":
        lines.pop()

    if len(lines) < 3:
        raise TableOutputError(f"{path.name} 表头少于 3 行")

    field_names = lines[2].split("\t")
    return field_names, len(lines) - 3


def read_bin_header(path: Path) -> tuple[int, int]:
    """读取 STBL 头部的字段数与数据行数。"""
    raw = path.read_bytes()
    if len(raw) < BIN_HEADER_SIZE:
        raise TableOutputError(f"{path.name} 小于 STBL 头部长度")

    magic, version, _flags, field_count, row_count, _schema_offset, _data_offset = (
        BIN_HEADER.unpack_from(raw, 0)
    )
    if magic != BIN_MAGIC:
        raise TableOutputError(f"{path.name} 魔数不是 STBL")
    if version != BIN_VERSION:
        raise TableOutputError(f"{path.name} 版本号 {version} 不是 {BIN_VERSION}")

    return field_count, row_count


def validate_outputs(staging_dir: Path) -> list[dict]:
    """校验 txt 与 bytes 成对、列数与行数一致，返回表摘要。"""
    txt_files = {path.stem: path for path in staging_dir.glob("*.txt")}
    bin_files = {path.stem: path for path in staging_dir.glob("*.bytes")}

    if not txt_files and not bin_files:
        raise TableOutputError("没有导出任何表")
    if txt_files.keys() != bin_files.keys():
        missing_bytes = sorted(txt_files.keys() - bin_files.keys())
        missing_txt = sorted(bin_files.keys() - txt_files.keys())
        raise TableOutputError(
            f"txt 与 bytes 不成对：缺 bytes {missing_bytes}，缺 txt {missing_txt}"
        )

    tables: list[dict] = []
    for name in sorted(txt_files):
        field_names, text_rows = read_txt_header(txt_files[name])
        bin_fields, bin_rows = read_bin_header(bin_files[name])

        if len(field_names) != bin_fields:
            raise TableOutputError(
                f"{name} 列数不一致：txt {len(field_names)}，bytes {bin_fields}"
            )
        if text_rows != bin_rows:
            raise TableOutputError(
                f"{name} 行数不一致：txt {text_rows}，bytes {bin_rows}"
            )

        tables.append(
            {
                "name": name,
                "fields": bin_fields,
                "rows": bin_rows,
                "txt": txt_files[name].name,
                "bytes": bin_files[name].name,
            }
        )

    return tables


def copy_to_config(staging_dir: Path, config_output: Path, tables: list[dict]) -> list[str]:
    """把暂存目录中的表产物复制到运行时配置目录，返回文件名列表。"""
    config_output.mkdir(parents=True, exist_ok=True)

    names: list[str] = []
    for table in tables:
        for key in ("txt", "bytes"):
            file_name = table[key]
            shutil.copy2(staging_dir / file_name, config_output / file_name)
            names.append(file_name)
    return names


def read_previous_manifest_files(config_output: Path) -> set[str]:
    """读取上一份清单记录的文件名，缺失或损坏时返回空集合。"""
    manifest_path = config_output / MANIFEST_NAME
    if not manifest_path.is_file():
        return set()

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"[export_client] 读取旧清单失败，跳过清理：{error}")
        return set()

    names: set[str] = set()
    for item in data.get("files", []):
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.add(item["name"])
    return names


def prune_outputs(config_output: Path, current_names: set[str], prune_orphans: bool) -> list[str]:
    """清理本次未生成的文件。

    默认只删除上一份清单记录过、本次不再生成的文件。开启 prune_orphans 时，
    再删除输出目录中所有不在本次产物里的 txt 与 bytes。
    """
    targets = read_previous_manifest_files(config_output) - current_names

    if prune_orphans:
        candidates = list(config_output.glob("*.txt")) + list(config_output.glob("*.bytes"))
        for path in candidates:
            if path.name not in current_names:
                targets.add(path.name)

    removed: list[str] = []
    for name in sorted(targets):
        path = config_output / name
        if path.is_file():
            path.unlink()
            removed.append(name)
    return removed


def collect_jenkins_info() -> dict:
    """收集 Jenkins 环境中的构建标识，供清单追溯。"""
    info: dict[str, str] = {}
    for key in JENKINS_ENV_KEYS:
        value = os.environ.get(key)
        if value:
            info[key] = value
    return info


def build_manifest(config_output: Path, tables: list[dict]) -> dict:
    """根据已部署文件生成清单，包含大小与 SHA256。"""
    files: list[dict] = []
    for table in tables:
        for key in ("txt", "bytes"):
            path = config_output / table[key]
            data = path.read_bytes()
            files.append(
                {
                    "name": path.name,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )

    manifest = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "jenkins": collect_jenkins_info(),
        "table_count": len(tables),
        "row_count": sum(table["rows"] for table in tables),
        "tables": tables,
        "files": files,
    }
    return manifest


def write_manifest(config_output: Path, manifest: dict) -> Path:
    """写出清单文件，返回清单路径。"""
    manifest_path = config_output / MANIFEST_NAME
    content = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    manifest_path.write_text(content, encoding="utf-8")
    return manifest_path


def upload_config(
    config_output: Path,
    file_names: list[str],
    upload_url: str,
    api_key: str,
    version: str,
) -> None:
    """把产物以 multipart 上传到本地热更服务器，失败时抛出异常。"""
    boundary = "----export_client_" + uuid.uuid4().hex
    body = bytearray()

    for file_name in file_names:
        path = config_output / file_name
        header = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="files"; filename="{file_name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        )
        body.extend(header.encode("utf-8"))
        body.extend(path.read_bytes())
        body.extend(b"\r\n")

    if version:
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(b'Content-Disposition: form-data; name="version"\r\n\r\n')
        body.extend(version.encode("utf-8"))
        body.extend(b"\r\n")

    body.extend(f"--{boundary}--\r\n".encode("utf-8"))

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
            payload = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise OSError(f"上传失败 HTTP {error.code}：{detail}") from error

    print(f"[export_client] stage=upload url={upload_url} files={len(file_names)}")
    print(f"[export_client] upload_response={payload[:300]}")


def parse_arguments() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="客户端一键导表：txt、bytes 和 C# 代码")
    parser.add_argument(
        "--input",
        default="design/table",
        help="Excel 目录或单个 xlsx 文件，默认 design/table",
    )
    parser.add_argument(
        "--config-out",
        default="client/project/BuildRes/config",
        help="运行时配置输出目录，默认 client/project/BuildRes/config",
    )
    parser.add_argument(
        "--code-out",
        default="client/project/Assets/Script/Table/Generated",
        help="C# 表代码输出目录，默认 client/project/Assets/Script/Table/Generated",
    )
    parser.add_argument("--skip-code", action="store_true", help="跳过 C# 表代码生成")
    parser.add_argument("--skip-data", action="store_true", help="跳过 txt 与 bytes 数据导出")
    parser.add_argument(
        "--prune-orphans",
        action="store_true",
        help="删除输出目录中本次未生成的其他 txt 与 bytes 表文件",
    )
    parser.add_argument(
        "--upload-url",
        default="",
        help="本地热更服务器地址，例如 http://127.0.0.1:8080；留空则不上传",
    )
    parser.add_argument("--api-key", default="", help="上传接口要求的 X-API-Key")
    parser.add_argument("--upload-version", default="", help="上传版本号，留空由服务器递增")
    parser.add_argument("--verbose", action="store_true", help="输出详细日志")
    return parser.parse_args()


def main() -> int:
    """脚本入口，返回进程退出码。"""
    args = parse_arguments()
    input_path = Path(args.input).resolve()
    config_output = Path(args.config_out).resolve()
    code_output = Path(args.code_out).resolve()

    if args.upload_url and not args.api_key:
        print("[export_client] 指定 --upload-url 时必须同时提供 --api-key")
        return EXIT_UPLOAD_FAILED
    if args.upload_url and args.skip_data:
        print("[export_client] --skip-data 与 --upload-url 不能同时使用")
        return EXIT_UPLOAD_FAILED

    if not input_path.exists():
        print(f"[export_client] 输入路径不存在：{input_path}")
        return EXIT_INPUT_MISSING

    print(f"[export_client] input={input_path}")
    print(f"[export_client] config_out={config_output}")
    print(f"[export_client] code_out={code_output}")

    try:
        with tempfile.TemporaryDirectory(prefix="table_export_") as temp_name:
            temp_dir = Path(temp_name)
            deployed_files: list[str] = []

            if not args.skip_data:
                print("[export_client] stage=export")
                text_client_dir = export_data(input_path, temp_dir, "txt", "txt")
                binary_client_dir = export_data(input_path, temp_dir, "bin", "bin")

                staging_dir = temp_dir / "staging"
                stage_outputs(text_client_dir, binary_client_dir, staging_dir)

                tables = validate_outputs(staging_dir)
                row_count = sum(table["rows"] for table in tables)
                print(
                    f"[export_client] stage=validate 表={len(tables)} 行={row_count} 结果=通过"
                )

                names = copy_to_config(staging_dir, config_output, tables)
                deployed_files = names
                removed = prune_outputs(config_output, set(names), args.prune_orphans)
                if removed:
                    print(f"[export_client] 清理旧文件：{', '.join(removed)}")

                manifest = build_manifest(config_output, tables)
                manifest_path = write_manifest(config_output, manifest)
                print(f"[export_client] stage=deploy 文件={len(names)} 清理={len(removed)}")
                print(f"[export_client] stage=manifest path={manifest_path}")

            if not args.skip_code:
                print("[export_client] stage=code")
                export_code(input_path, code_output)
                print(f"[export_client] C# 代码已生成到 {code_output}")

            if args.upload_url:
                upload_files = list(deployed_files) + [MANIFEST_NAME]
                try:
                    upload_config(
                        config_output,
                        upload_files,
                        args.upload_url,
                        args.api_key,
                        args.upload_version,
                    )
                except OSError as error:
                    print(f"[export_client] 上传失败：{error}")
                    return EXIT_UPLOAD_FAILED
    except TableOutputError as error:
        print(f"[export_client] 校验失败：{error}")
        return EXIT_VALIDATE_FAILED
    except subprocess.CalledProcessError as error:
        print(f"[export_client] 子进程失败：{error}")
        return EXIT_EXPORT_FAILED
    except OSError as error:
        print(f"[export_client] 文件操作失败：{error}")
        return EXIT_IO_FAILED

    print("[export_client] 完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

