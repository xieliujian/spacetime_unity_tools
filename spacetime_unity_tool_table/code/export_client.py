#!/usr/bin/env python3
"""客户端一键导表脚本。

按现有 main.py 的导出能力生成客户端 txt、STBL 二进制和 C# 表代码，
然后把数据按运行时约定复制到 BuildRes/config：
- txt 保持 .txt
- bin 重命名为 .bytes

本地开发和 Jenkins 都调用本脚本，保证输出目录一致。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
MAIN_SCRIPT = SCRIPT_DIR / "main.py"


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


def copy_text_files(source_dir: Path, config_output: Path) -> int:
    """复制 txt 数据文件，返回复制数量。"""
    if not source_dir.is_dir():
        print(f"[export_client] 跳过 txt：目录不存在 {source_dir}")
        return 0

    config_output.mkdir(parents=True, exist_ok=True)
    count = 0
    for source_file in sorted(source_dir.glob("*.txt")):
        target_file = config_output / source_file.name
        shutil.copy2(source_file, target_file)
        count += 1
    return count


def copy_binary_files(source_dir: Path, config_output: Path) -> int:
    """复制 bin 数据文件并改名为 .bytes，返回复制数量。"""
    if not source_dir.is_dir():
        print(f"[export_client] 跳过 bin：目录不存在 {source_dir}")
        return 0

    config_output.mkdir(parents=True, exist_ok=True)
    count = 0
    for source_file in sorted(source_dir.glob("*.bin")):
        target_file = config_output / f"{source_file.stem}.bytes"
        shutil.copy2(source_file, target_file)
        count += 1
    return count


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
    parser.add_argument("--verbose", action="store_true", help="输出详细日志")
    return parser.parse_args()


def main() -> int:
    """脚本入口，返回进程退出码。"""
    args = parse_arguments()
    input_path = Path(args.input).resolve()
    config_output = Path(args.config_out).resolve()
    code_output = Path(args.code_out).resolve()

    if not input_path.exists():
        print(f"[export_client] 输入路径不存在：{input_path}")
        return 1

    if args.verbose:
        print(f"[export_client] input={input_path}")
        print(f"[export_client] config_out={config_output}")
        print(f"[export_client] code_out={code_output}")

    try:
        with tempfile.TemporaryDirectory(prefix="table_export_") as temp_name:
            temp_dir = Path(temp_name)

            if not args.skip_data:
                text_client_dir = export_data(input_path, temp_dir, "txt", "txt")
                binary_client_dir = export_data(input_path, temp_dir, "bin", "bin")
                text_count = copy_text_files(text_client_dir, config_output)
                binary_count = copy_binary_files(binary_client_dir, config_output)
                print(f"[export_client] 已复制 txt {text_count} 个，bytes {binary_count} 个")

            if not args.skip_code:
                export_code(input_path, code_output)
                print(f"[export_client] C# 代码已生成到 {code_output}")
    except subprocess.CalledProcessError as error:
        print(f"[export_client] 子进程失败：{error}")
        return error.returncode
    except OSError as error:
        print(f"[export_client] 文件操作失败：{error}")
        return 1

    print("[export_client] 完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())