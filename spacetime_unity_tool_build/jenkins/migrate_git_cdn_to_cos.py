"""把本地旧资源 CDN 工作副本一次性导入腾讯云 COS。

脚本不访问 GitHub，只读取调用方指定的本地工作副本；桶名和公开基础地址来自平台配置，
密钥继续只从 ``COS_SECRET_ID``、``COS_SECRET_KEY`` 和可选 ``COS_SECURITY_TOKEN`` 读取。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from platform_config import load_platforms

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))

from core.errors import PublishError  # noqa: E402
from core.platforms import BuildPlatform  # noqa: E402
from integrations.cos import TencentCosGateway  # noqa: E402
from resource_hotupdate.cos_mirror import import_git_cdn_checkout  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    """校验本地源目录和统一桶配置后导入所有平台版本并最后切换入口。"""
    parser = argparse.ArgumentParser(description="把本地 Git CDN 工作副本一次性导入 COS")
    parser.add_argument("--source", required=True, help="本地 spacetime_game_template_res_cdn 工作副本")
    arguments = parser.parse_args(argv)
    settings = load_platforms()
    mobile = tuple(settings[name] for name in ("android", "ios") if name in settings)
    buckets = {str(item.get("cos_bucket", "")).strip() for item in mobile}
    regions = {str(item.get("cos_region", "")).strip() for item in mobile}
    buckets.discard("")
    regions.discard("")
    if len(buckets) != 1 or len(regions) != 1:
        print("[migrate] Android、iOS 必须配置同一个非空 COS 桶和地域", file=sys.stderr)
        return 1
    base_urls: dict[BuildPlatform, str] = {}
    for name, platform in (("android", BuildPlatform.ANDROID), ("ios", BuildPlatform.IOS)):
        value = settings.get(name, {}).get("cos_file_list_base_url", "").strip()
        if value:
            base_urls[platform] = value
    try:
        results = import_git_cdn_checkout(
            Path(arguments.source).expanduser().resolve(),
            base_urls,
            gateway=TencentCosGateway.from_environment(next(iter(buckets)), next(iter(regions))),
        )
    except (OSError, PublishError, RuntimeError, ValueError) as error:
        print(f"[migrate] 导入 COS 失败：{error}", file=sys.stderr)
        return 1
    for result in results:
        print(
            f"[migrate] {result.platform.value} version_{result.file_list_no} "
            f"uploaded={len(result.uploaded_keys)} reused={len(result.reused_keys)} "
            f"entry={result.entry_url}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
