"""配置打包编排与表工具转换器的回归测试。"""

from __future__ import annotations

import json
import struct
from pathlib import Path

from resource.config_package import MANIFEST_NAME, package_config
from resource.tasks.config import ConfigTransformOutput, ConfigTransformRequest
from resource.table_tool import TableToolConfigTransformer

TXT_BOM = bytes([239, 187, 191])
SEP = chr(13) + chr(10)
TAB = chr(9)


def _demo_text() -> bytes:
    """构造带 BOM 与 CRLF 的两列一行 txt。"""
    lines = [
        TAB.join(("c", "c")),
        TAB.join(("int", "int")),
        TAB.join(("Id", "Value")),
        TAB.join(("1", "2")),
    ]
    return TXT_BOM + (SEP.join(lines) + SEP).encode("utf-8")


def _demo_binary() -> bytes:
    """构造头部声明两列一行的 STBL 字节。"""
    return struct.pack("<4sHHHIII10s", b"STBL", 1, 0, 2, 1, 32, 32, bytes(10))


class _FakeTransformer:
    """返回固定 txt 与 bytes 的转换器替身。"""

    def __init__(self) -> None:
        self.transform_calls = 0

    def discover_outputs(self, request: ConfigTransformRequest) -> tuple[str, ...]:
        del request
        return ("config/demo.bytes", "config/demo.txt")

    def transform(
        self, request: ConfigTransformRequest
    ) -> tuple[ConfigTransformOutput, ...]:
        del request
        self.transform_calls += 1
        return (
            ConfigTransformOutput("config/demo.bytes", _demo_binary()),
            ConfigTransformOutput("config/demo.txt", _demo_text()),
        )


def _input_dir(root: Path) -> Path:
    """创建最小配表输入目录。"""
    source = root / "table"
    source.mkdir()
    (source / "demo.xlsx").write_bytes(b"placeholder")
    return source


def test_package_config_writes_files_and_manifest(tmp_path: Path) -> None:
    """验证任务链路把 txt、bytes 与清单落到输出目录。"""
    source = _input_dir(tmp_path)
    output = tmp_path / "config"
    transformer = _FakeTransformer()

    result = package_config(
        source,
        output,
        transformer=transformer,
        work_dir=tmp_path / "work",
        write_manifest=True,
    )

    assert result.table_count == 1
    assert result.row_count == 1
    assert (output / "demo.txt").read_bytes().startswith(TXT_BOM)
    assert (output / "demo.bytes").is_file()
    manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["table_count"] == 1
    assert manifest["row_count"] == 1
    assert transformer.transform_calls == 1


def test_package_config_skips_manifest_by_default(tmp_path: Path) -> None:
    """验证默认只产出表文件，不写清单。"""
    source = _input_dir(tmp_path)
    output = tmp_path / "config"

    package_config(source, output, transformer=_FakeTransformer())

    assert (output / "demo.txt").is_file()
    assert (output / "demo.bytes").is_file()
    assert not (output / MANIFEST_NAME).exists()


def test_package_config_prunes_files_from_previous_manifest(tmp_path: Path) -> None:
    """验证默认清理只删除上一份清单记录过的文件。"""
    source = _input_dir(tmp_path)
    output = tmp_path / "config"
    output.mkdir()
    (output / "old.txt").write_bytes(b"old")
    (output / MANIFEST_NAME).write_text(
        json.dumps({"files": [{"name": "old.txt"}]}), encoding="utf-8"
    )

    result = package_config(
        source, output, transformer=_FakeTransformer(), work_dir=tmp_path / "work"
    )

    assert result.removed == ("old.txt",)
    assert not (output / "old.txt").exists()


def _write_fake_table_tool(root: Path) -> Path:
    """创建只产出固定 txt 与 bin 的假表工具。"""
    tool = root / "table_tool"
    code = tool / "code"
    code.mkdir(parents=True)
    source_lines = [
        "import argparse",
        "import struct",
        "from pathlib import Path",
        "",
        "parser = argparse.ArgumentParser()",
        'parser.add_argument("-i")',
        'parser.add_argument("-o")',
        'parser.add_argument("-f")',
        'parser.add_argument("-t")',
        "args = parser.parse_args()",
        'client = Path(args.o) / "client"',
        "client.mkdir(parents=True, exist_ok=True)",
        "tab = chr(9)",
        "sep = chr(13) + chr(10)",
        'if args.f == "txt":',
        '    lines = ["c" + tab + "c", "int" + tab + "int", "Id" + tab + "Value", "1" + tab + "2"]',
        '    text = (sep.join(lines) + sep).encode("utf-8")',
        '    (client / "item.txt").write_bytes(bytes([239, 187, 191]) + text)',
        "else:",
        '    header = struct.pack("<4sHHHIII10s", b"STBL", 1, 0, 2, 1, 32, 32, bytes(10))',
        '    (client / "item.bin").write_bytes(header)',
    ]
    (code / "main.py").write_text(chr(10).join(source_lines), encoding="utf-8")
    return tool


def test_table_tool_transformer_maps_txt_and_bytes(tmp_path: Path) -> None:
    """验证转换器调用表工具并按逻辑路径输出 txt 与 bytes。"""
    tool = _write_fake_table_tool(tmp_path)
    source = _input_dir(tmp_path)
    transformer = TableToolConfigTransformer(tool)
    request = ConfigTransformRequest(
        source_root=source,
        output_prefix="config",
        schema_snapshot_id="snap",
        emit_debug_text=True,
    )

    assert transformer.discover_outputs(request) == (
        "config/item.bytes",
        "config/item.txt",
    )
    outputs = transformer.transform(request)
    assert [item.logical_path for item in outputs] == [
        "config/item.bytes",
        "config/item.txt",
    ]
    assert outputs[1].content.startswith(TXT_BOM)

