"""打包阶段的 Unity C# 编译响应文件配置工具。"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Generator

DEBUG_DEFINE = "DEBUG_MODE"
DEFINE_PREFIX = "-define:"
RESPONSE_RELATIVE_PATH = Path("Assets") / "csc.rsp"


def _filter_debug_define(content: str) -> list[str]:
    """移除响应文本中的 DEBUG_MODE，同时保留其他编译选项和宏。"""
    filtered_lines: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        is_define_line = line.startswith(DEFINE_PREFIX)
        if not is_define_line:
            if line:
                filtered_lines.append(line)
            continue

        define_text = line[len(DEFINE_PREFIX) :]
        symbols = [symbol.strip() for symbol in define_text.split(";")]
        kept_symbols = [symbol for symbol in symbols if symbol and symbol != DEBUG_DEFINE]
        if kept_symbols:
            filtered_lines.append(DEFINE_PREFIX + ";".join(kept_symbols))

    return filtered_lines


@contextmanager
def debug_define_response_file(project_root: Path, is_enabled: bool) -> Generator[Path, None, None]:
    """在打包期间临时写入 csc.rsp，并在构建结束后恢复原文件。

    :param project_root: Unity 工程根目录。
    :param is_enabled: 是否在本轮构建中定义 DEBUG_MODE。
    :yield: 临时响应文件路径。
    """
    response_path = project_root / RESPONSE_RELATIVE_PATH
    is_file_exists = response_path.is_file()
    original_bytes = response_path.read_bytes() if is_file_exists else b""
    original_content = original_bytes.decode("utf-8-sig") if is_file_exists else ""
    try:
        if is_enabled or is_file_exists:
            response_lines = _filter_debug_define(original_content)
            if is_enabled:
                response_lines.append(DEFINE_PREFIX + DEBUG_DEFINE)
            response_content = "\n".join(response_lines)
            if response_content:
                response_content += "\n"
            response_path.parent.mkdir(parents=True, exist_ok=True)
            response_path.write_bytes(response_content.encode("utf-8"))

        yield response_path
    finally:
        if is_file_exists:
            response_path.write_bytes(original_bytes)
        elif response_path.exists():
            response_path.unlink()
