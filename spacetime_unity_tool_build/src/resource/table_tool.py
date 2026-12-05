"""表工具转换器：调用 spacetime_unity_tool_table 生成 txt 与 STBL bytes。

本模块实现 ConfigTransformer 端口。导出在临时目录完成，校验通过后才把
字节交给 config 任务提交 CAS，不修改项目工作区。
"""

from __future__ import annotations

import locale
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from resource.tasks.config import ConfigTransformOutput, ConfigTransformRequest

TXT_BOM = b"\xef\xbb\xbf"
BIN_MAGIC = b"STBL"
BIN_VERSION = 1
BIN_HEADER_SIZE = 32
# magic(4s) version(H) flags(H) fieldCount(H) rowCount(I) schemaOffset(I) dataOffset(I)
BIN_HEADER = struct.Struct("<4sHHHIII")


class TableToolError(RuntimeError):
    """表工具执行失败或产物校验不通过。"""


class TableToolConfigTransformer:
    """调用表工具导出配置，并转换为 config 任务的输出契约。

    参数：
        table_tool_dir: spacetime_unity_tool_table 的绝对路径。
        python_executable: 调用表工具的 Python 解释器，默认当前解释器。
        timeout: 单次导出的超时秒数。

    约束与副作用：
        只在临时目录生成中间产物；缓存同一输入与文本开关的结果，供规划和执行复用。
    """

    def __init__(
        self,
        table_tool_dir: Path,
        *,
        python_executable: str | None = None,
        timeout: float = 300.0,
    ) -> None:
        """校验表工具目录并保存调用参数。"""
        if not isinstance(table_tool_dir, Path) or not table_tool_dir.is_absolute():
            raise ValueError("table_tool_dir 必须是绝对 Path")
        main_script = table_tool_dir / "code" / "main.py"
        if not main_script.is_file():
            raise FileNotFoundError(main_script)
        if timeout <= 0:
            raise ValueError("timeout 必须大于 0")

        self._table_tool_dir = table_tool_dir
        self._main_script = main_script
        self._python = python_executable or sys.executable
        self._timeout = timeout
        self._cache: dict[tuple[str, bool], dict[str, bytes]] = {}

    def discover_outputs(self, request: ConfigTransformRequest) -> tuple[str, ...]:
        """返回按 UTF-8 排序的配置逻辑路径。"""
        outputs = self._outputs(request)
        return tuple(sorted(outputs, key=lambda value: value.encode("utf-8")))

    def transform(
        self, request: ConfigTransformRequest
    ) -> tuple[ConfigTransformOutput, ...]:
        """返回与规划顺序一致的配置字节。"""
        outputs = self._outputs(request)
        ordered = sorted(outputs, key=lambda value: value.encode("utf-8"))
        return tuple(ConfigTransformOutput(path, outputs[path]) for path in ordered)

    def _outputs(self, request: ConfigTransformRequest) -> dict[str, bytes]:
        """导出并缓存一次配置字节。"""
        cache_key = (str(request.source_root), request.emit_debug_text)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        exported = self._export(request.source_root)
        selected: dict[str, bytes] = {}
        for name in sorted(exported):
            text_bytes, binary_bytes = exported[name]
            if request.emit_debug_text:
                selected[f"config/{name}.txt"] = text_bytes
            selected[f"config/{name}.bytes"] = binary_bytes

        if not selected:
            raise TableToolError("表工具没有生成任何配置产物")
        self._cache[cache_key] = selected
        return selected

    def _export(self, source_root: Path) -> dict[str, tuple[bytes, bytes]]:
        """导出 txt 与 bin，并按表名校验成对与行列数。"""
        with tempfile.TemporaryDirectory(prefix="table_tool_export_") as temp_name:
            temp_dir = Path(temp_name)
            text_dir = self._run_export(source_root, temp_dir / "txt", "txt")
            binary_dir = self._run_export(source_root, temp_dir / "bin", "bin")

            texts = {path.stem: path.read_bytes() for path in text_dir.glob("*.txt")}
            binaries = {
                path.stem: path.read_bytes() for path in binary_dir.glob("*.bin")
            }
            if texts.keys() != binaries.keys():
                missing_bytes = sorted(texts.keys() - binaries.keys())
                missing_text = sorted(binaries.keys() - texts.keys())
                raise TableToolError(
                    f"txt 与 bytes 不成对：缺 bytes {missing_bytes}，缺 txt {missing_text}"
                )

            result: dict[str, tuple[bytes, bytes]] = {}
            for name in sorted(texts):
                self._validate_pair(name, texts[name], binaries[name])
                result[name] = (texts[name], binaries[name])
            return result

    def _run_export(
        self, source_root: Path, output_root: Path, data_format: str
    ) -> Path:
        """调用 main.py 导出一种格式，返回 client 子目录。"""
        command = [
            self._python,
            str(self._main_script),
            "-i",
            str(source_root),
            "-o",
            str(output_root),
            "-f",
            data_format,
            "-t",
            "client",
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise TableToolError(f"表工具导出 {data_format} 超时") from error

        if completed.returncode != 0:
            detail = self._decode(completed.stderr or completed.stdout)
            raise TableToolError(
                f"表工具导出 {data_format} 失败，退出码 {completed.returncode}："
                + detail[-500:]
            )
        return output_root / "client"

    @staticmethod
    def _decode(data: bytes) -> str:
        """按系统区域编码解码子进程输出。"""
        encoding = locale.getpreferredencoding(False)
        return data.decode(encoding, errors="replace")

    @staticmethod
    def _validate_pair(name: str, text_bytes: bytes, binary_bytes: bytes) -> None:
        """校验 txt 的 BOM、表头与 bytes 的 STBL 头部一致。"""
        if not text_bytes.startswith(TXT_BOM):
            raise TableToolError(f"{name}.txt 缺少 UTF-8 BOM")

        text = text_bytes[len(TXT_BOM):].decode("utf-8")
        lines = text.split("\r\n")
        while lines and lines[-1] == "":
            lines.pop()
        if len(lines) < 3:
            raise TableToolError(f"{name}.txt 表头少于 3 行")

        field_count = len(lines[2].split("\t"))
        row_count = len(lines) - 3

        if len(binary_bytes) < BIN_HEADER_SIZE:
            raise TableToolError(f"{name}.bin 小于 STBL 头部长度")
        (
            magic,
            version,
            _flags,
            bin_fields,
            bin_rows,
            _schema_offset,
            _data_offset,
        ) = BIN_HEADER.unpack_from(binary_bytes, 0)

        if magic != BIN_MAGIC:
            raise TableToolError(f"{name}.bin 魔数不是 STBL")
        if version != BIN_VERSION:
            raise TableToolError(f"{name}.bin 版本号 {version} 不是 {BIN_VERSION}")
        if bin_fields != field_count:
            raise TableToolError(
                f"{name} 列数不一致：txt {field_count}，bytes {bin_fields}"
            )
        if bin_rows != row_count:
            raise TableToolError(
                f"{name} 行数不一致：txt {row_count}，bytes {bin_rows}"
            )

