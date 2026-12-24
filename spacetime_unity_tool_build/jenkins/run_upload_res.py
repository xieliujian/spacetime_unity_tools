"""Jenkins Android/iOS 资源 Upload 入口。

脚本从 Jenkins 参数读取固定 ``RESOURCE_COMMIT`` 与 Source 身份，从平台配置读取
BuildRes、CDN、发布状态仓库及分支，然后调用已实现的 Git 完整发布编排。自动任务必须
提供 ``SOURCE_JOB`` 与 ``SOURCE_BUILD_NO``，手动任务将两者留空但仍须填写明确提交。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from platform_config import load_platform, remote_url_for_host

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))

from core.errors import PublishError  # noqa: E402
from integrations.cos import TencentCosGateway  # noqa: E402
from integrations.git_repository import GitCliRepository  # noqa: E402
from resource_hotupdate.cos_mirror import mirror_published_release  # noqa: E402
from resource_hotupdate.git_publish import (  # noqa: E402
    GitPublishIncompleteError,
    GitPublishResult,
    publish_git_release,
)
from resource_hotupdate.jenkins_upload import (  # noqa: E402
    format_console_lines,
    format_failure_line,
    format_request_failure_line,
    format_result_line,
    load_platform_upload_config,
    parse_upload_request,
)
from wechat_resources.publisher import publish_wechat_resources  # noqa: E402


def _find_template_root(start: Path) -> Path | None:
    """向上查找模板仓库根目录，保持与其他 Jenkins 入口一致。"""
    for candidate in (start, *start.parents):
        has_table = (candidate / "design" / "table").is_dir()
        has_tools = (candidate / "client" / "spacetime_unity_tools").is_dir()
        if has_table and has_tools:
            return candidate
    return None


def _report(text: str) -> None:
    """输出 description-setter 可捕获的单行 Jenkins 描述。"""
    print("[结果] " + text, flush=True)


def _print_result(result: GitPublishResult) -> None:
    """打印结构化控制台摘要和成功描述行。"""
    if not isinstance(result, GitPublishResult):
        raise TypeError("result 必须是 GitPublishResult")
    for line in format_console_lines(result):
        print("[upload] " + line, flush=True)
    _report(format_result_line(result))


def _workspace_root(template_root: Path) -> Path:
    """返回已解析的临时 Git 克隆根目录。"""
    configured = os.environ.get("HOTUPDATE_WORK_ROOT", "").strip()
    if configured:
        candidate = Path(configured)
    else:
        candidate = template_root.parent / "hotupdate-work"
    return candidate.resolve()


def _run_wechat_upload(template_root: Path, settings: dict[str, str]) -> int:
    """把固定 WebGL 资源提交发布到 COS，并在全部对象回读后切换入口。"""
    commit = os.environ.get("RESOURCE_COMMIT", "").strip().lower()
    source_job = os.environ.get("SOURCE_JOB", "").strip()
    source_build_no = os.environ.get("SOURCE_BUILD_NO", "").strip()
    try:
        if bool(source_job) != bool(source_build_no):
            raise ValueError("SOURCE_JOB 与 SOURCE_BUILD_NO 必须同时填写或同时留空")
        resource_repo = remote_url_for_host(settings["resource_repo"])
        cos_bucket = settings["cos_bucket"].strip()
        cos_region = settings["cos_region"].strip()
        cos_base_url = settings["cos_file_list_base_url"].strip()
        gateway = TencentCosGateway.from_environment(cos_bucket, cos_region)
        result = publish_wechat_resources(
            resource_repo,
            commit,
            cos_base_url,
            gateway=gateway,
            workspace_root=_workspace_root(template_root),
        )
    except (KeyError, OSError, PublishError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"[wechat-upload] 微信资源发布失败：{error}", file=sys.stderr)
        _report("失败：微信资源发布")
        return 1
    print(
        "[upload] platform=webgl "
        f"resource_commit={result.resource_commit} "
        f"uploaded={len(result.uploaded_keys)} reused={len(result.reused_keys)} "
        f"entry={result.entry_url}",
        flush=True,
    )
    _report("成功：微信资源 " + result.resource_commit[:12])
    return 0


def main() -> int:
    """解析 Jenkins 环境并执行一次 Android 或 iOS 资源发布。"""
    template_root = _find_template_root(MODULE_DIR)
    if template_root is None:
        print(f"[run_upload_res] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    platform_name = os.environ.get("RES_PLATFORM", "").strip().lower()
    platform_settings = load_platform(platform_name)
    if platform_settings is None:
        print(f"[run_upload_res] 平台配置里没有 {platform_name}", file=sys.stderr)
        _report("失败：平台配置缺少 " + (platform_name or "RES_PLATFORM"))
        return 1
    if platform_name == "webgl":
        return _run_wechat_upload(template_root, dict(platform_settings))
    try:
        settings = dict(platform_settings)
        for field_name in ("resource_repo", "cdn_repo", "publish_state_repo"):
            settings[field_name] = remote_url_for_host(settings[field_name])
        config = load_platform_upload_config(platform_name, settings)
        request = parse_upload_request(
            os.environ,
            config,
            _workspace_root(template_root),
        )
    except (KeyError, TypeError, ValueError) as error:
        print(f"[run_upload_res] Upload 参数校验失败：{error}", file=sys.stderr)
        _report("失败：Upload 参数校验失败，原因见控制台")
        return 1

    try:
        git_gateway = GitCliRepository()
        result = publish_git_release(request, gateway=git_gateway)
    except GitPublishIncompleteError as error:
        partial = error.result
        print(f"[run_upload_res] 发布状态同步失败：{error.detail}", file=sys.stderr)
        for line in format_console_lines(partial):
            print("[upload] " + line, flush=True)
        _report(format_failure_line(partial.metadata, cdn_commit=partial.cdn_commit))
        return 1
    except (OSError, PublishError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"[run_upload_res] 资源发布失败：{error}", file=sys.stderr)
        _report(format_request_failure_line(request))
        return 1

    _print_result(result)

    cos_bucket = settings.get("cos_bucket", "").strip()
    if cos_bucket:
        cos_region = settings.get("cos_region", "").strip()
        cos_base_url = settings.get("cos_file_list_base_url", "").strip()
        try:
            mirror = mirror_published_release(
                request.platform,
                request.cdn,
                result.cdn_commit,
                cos_base_url,
                gateway=TencentCosGateway.from_environment(cos_bucket, cos_region),
                git_gateway=git_gateway,
                workspace_root=request.workspace_root,
            )
        except (OSError, PublishError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            print(f"[run_upload_res] 本地发布成功，COS 镜像失败：{error}", file=sys.stderr)
            _report(format_failure_line(result.metadata, cdn_commit=result.cdn_commit))
            return 1
        print(
            "[upload] cos_mirror="
            f"platform={mirror.platform.value} version={mirror.file_list_no} "
            f"uploaded={len(mirror.uploaded_keys)} reused={len(mirror.reused_keys)} "
            f"entry={mirror.entry_url}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        configurable_stream = cast(Any, _stream)
        if hasattr(_stream, "reconfigure"):
            configurable_stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
