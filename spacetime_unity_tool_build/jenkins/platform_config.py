"""平台配置读取：从 config/platforms.toml 取资源仓库、工作目录、音效来源与构建目标。

平台差异集中写在 TOML 里，Jenkins 入口脚本只按平台名取配置。
新增平台时在 TOML 里加一节，同时把任务写进 job_setup.py 的 PRESETS 与 VIEWS。
"""

from __future__ import annotations

import os
from pathlib import Path

try:
    # Python 3.11 起 TOML 解析在标准库
    import tomllib
except ModuleNotFoundError:
    # Python 3.10 使用 tools 仓库已有的 tomli 依赖
    import tomli as tomllib

# 平台配置文件位置，与本模块同目录下的 config 子目录
PLATFORM_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "platforms.toml"

# 未设置 RES_PLATFORM 时使用的平台
DEFAULT_PLATFORM = "windows"

# 每个平台必须提供的字段，缺失时直接报错，避免静默使用空路径
REQUIRED_FIELDS = (
    "label",
    "resource_repo",
    "resource_dir",
    "audio_source",
    "build_target",
)


def load_platforms() -> dict[str, dict[str, str]]:
    """读取全部平台配置。

    返回：
        平台名到配置表的字典，例如 {"windows": {...}, "android": {...}}。

    异常：
        配置文件不存在时抛 FileNotFoundError；
        某个平台缺少必需字段时抛 ValueError。
    """
    is_config_exists = PLATFORM_CONFIG_PATH.is_file()
    if not is_config_exists:
        raise FileNotFoundError("缺少平台配置文件：" + str(PLATFORM_CONFIG_PATH))

    content = PLATFORM_CONFIG_PATH.read_text(encoding="utf-8")
    platforms = tomllib.loads(content)
    for platform_name in platforms:
        platform_settings = platforms[platform_name]
        for field_name in REQUIRED_FIELDS:
            has_field = field_name in platform_settings
            if not has_field:
                raise ValueError(
                    "平台配置 {} 缺少字段 {}".format(platform_name, field_name)
                )

    return platforms


def load_platform(name: str) -> dict[str, str] | None:
    """按平台名取配置。

    参数：
        name: 平台名，例如 windows 或 android。

    返回：
        该平台的配置表，未配置时返回 None。
    """
    platforms = load_platforms()
    platform_settings = platforms.get(name)
    return platform_settings


def resolve_platform_name() -> str:
    """读取 RES_PLATFORM 环境变量。

    返回：
        去掉首尾空白并转小写后的平台名，未设置时返回 DEFAULT_PLATFORM。
    """
    value = os.environ.get("RES_PLATFORM", DEFAULT_PLATFORM).strip().lower()
    return value


def remote_url_for_host(url: str) -> str:
    """非 Windows 宿主把 GitHub HTTPS 仓库地址转为 SSH，避免本机 Jenkins 走慢速 HTTPS。"""
    is_github_https = url.startswith("https://github.com/")
    if os.name != "nt" and is_github_https:
        return "git@github.com:" + url[len("https://github.com/") :]
    return url


def github_git_config_args() -> list[str]:
    """返回 git 命令前参数：非 Windows 宿主临时把 GitHub HTTPS 重写到 SSH。"""
    if os.name == "nt":
        return []
    return ["-c", "url.git@github.com:.insteadOf=https://github.com/"]

