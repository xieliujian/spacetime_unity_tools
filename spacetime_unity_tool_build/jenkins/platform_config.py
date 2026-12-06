"""平台配置读取：资源仓库、工作目录、音效来源与构建目标。

平台差异集中写在 config/platforms.json，Jenkins 入口脚本按平台名取配置。
新增平台时只改 JSON，不需要再改脚本里的常量。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

PLATFORM_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "platforms.json"
DEFAULT_PLATFORM = "windows"


def load_platforms() -> dict[str, dict[str, str]]:
    """读取全部平台配置。"""
    is_config_exists = PLATFORM_CONFIG_PATH.is_file()
    if not is_config_exists:
        raise FileNotFoundError("缺少平台配置文件：" + str(PLATFORM_CONFIG_PATH))

    content = PLATFORM_CONFIG_PATH.read_text(encoding="utf-8")
    platforms = json.loads(content)
    return platforms


def load_platform(name: str) -> dict[str, str] | None:
    """按平台名取配置，未配置的平台返回 None。"""
    platforms = load_platforms()
    platform = platforms.get(name)
    return platform


def resolve_platform_name() -> str:
    """读取 RES_PLATFORM 环境变量，未设置时用 windows。"""
    value = os.environ.get("RES_PLATFORM", DEFAULT_PLATFORM).strip().lower()
    return value

