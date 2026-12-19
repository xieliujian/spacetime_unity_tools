"""资源构建成功后的 Jenkins Upload 自动触发适配。

Jenkins 构建环境会读取当前资源仓库 HEAD，并用结构化参数触发对应平台的 Upload Job。
本地执行且不存在 Jenkins 上下文时跳过通知。Jenkins 用户名和 API Token 只通过短期
凭据租约参与 HTTP Authorization，不写入日志。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))

from configuration.model import SecretRef  # noqa: E402
from core.platforms import BuildPlatform  # noqa: E402
from integrations.http import UrllibHttpTransport  # noqa: E402
from integrations.jenkins import JenkinsJobClient  # noqa: E402
from integrations.secrets import BasicAuthorizationSecretProvider  # noqa: E402
from ports.ci import CiJobHandle, CiJobRequest  # noqa: E402
from resource_hotupdate.jenkins_trigger import build_upload_trigger_request  # noqa: E402

_JENKINS_CONTEXT_KEYS = ("JENKINS_URL", "JOB_NAME", "BUILD_NUMBER")
_RESOURCE_BRANCH = "main"
_GIT_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_INT32_MAX = 2**31 - 1
_GIT_REPOSITORY_OVERRIDE_KEYS = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CEILING_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_DIR",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_QUARANTINE_PATH",
        "GIT_WORK_TREE",
    }
)


class UploadTriggerClient(Protocol):
    """自动 Upload 所需的最小 Jenkins 触发接口。"""

    def trigger_parameterized_with_crumb(self, request: CiJobRequest) -> CiJobHandle:
        """获取 crumb 后触发请求并返回队列句柄。"""
        ...


def _positive_build_number(value: str, field_name: str) -> int:
    """把 Jenkins 构建号文本解析为正 Int32。"""
    text = value.strip()
    if not text.isascii() or not text.isdigit():
        raise RuntimeError(f"{field_name} 必须是正整数")
    parsed = int(text)
    if parsed <= 0 or parsed > _INT32_MAX:
        raise RuntimeError(f"{field_name} 必须是正 Int32")
    return parsed


def read_git_head(repo_dir: Path) -> str:
    """读取资源仓库当前 HEAD 并校验完整提交 SHA。

    参数：
        repo_dir: 已提交并推送的资源仓库目录。

    返回：
        完整小写 Git 提交 SHA。

    异常：
        目录、Git 命令、输出结构或 SHA 非法时抛出 ``RuntimeError``。

    约束与副作用：
        读取远端 ``main`` 并确认本地 HEAD 是远端提交的祖先；只读工作树对象，移除
        会重定向仓库的环境变量。
    """
    if not isinstance(repo_dir, Path) or not repo_dir.is_dir():
        raise RuntimeError(f"资源仓库目录不存在: {repo_dir}")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _GIT_REPOSITORY_OVERRIDE_KEYS
        and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
    }
    environment["GIT_TERMINAL_PROMPT"] = "0"
    fetch = subprocess.run(
        ["git", "-C", str(repo_dir), "fetch", "--quiet", "origin", _RESOURCE_BRANCH],
        capture_output=True,
        check=False,
        env=environment,
    )
    if fetch.returncode != 0:
        raise RuntimeError("读取资源远端 main 失败，无法确认 RESOURCE_COMMIT")
    ancestor = subprocess.run(
        ["git", "-C", str(repo_dir), "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD"],
        capture_output=True,
        check=False,
        env=environment,
    )
    if ancestor.returncode == 1:
        raise RuntimeError("资源仓库 HEAD 尚未推送到 origin/main")
    if ancestor.returncode != 0:
        raise RuntimeError("无法确认资源仓库 HEAD 与 origin/main 的关系")
    completed = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        check=False,
        env=environment,
    )
    if completed.returncode != 0:
        raise RuntimeError("读取资源仓库 HEAD 失败")
    commit = completed.stdout.decode("ascii", errors="replace").strip()
    if _GIT_COMMIT_PATTERN.fullmatch(commit) is None:
        raise RuntimeError("资源仓库 HEAD 不是完整 Git 提交 SHA")
    return commit


def _create_trigger_client(
    base_url: str,
    environment: Mapping[str, str],
) -> UploadTriggerClient:
    """按 Jenkins 环境凭据创建真实 HTTP 触发客户端。"""
    user = environment.get("JENKINS_USER", "").strip()
    token = environment.get("JENKINS_API_TOKEN", "").strip()
    has_user = bool(user)
    has_token = bool(token)
    if has_user != has_token:
        raise RuntimeError("JENKINS_USER 与 JENKINS_API_TOKEN 必须同时配置")
    transport = UrllibHttpTransport()
    if not has_user:
        client = JenkinsJobClient(base_url, transport)
        return client
    provider = BasicAuthorizationSecretProvider(environment=environment)
    credential = SecretRef("secret://env/JENKINS_USER")
    client = JenkinsJobClient(
        base_url,
        transport,
        credential=credential,
        secret_provider=provider,
    )
    return client


def notify_upload(
    platform: BuildPlatform,
    platform_settings: Mapping[str, str],
    repo_dir: Path,
    *,
    environ: Mapping[str, str] | None = None,
    client: UploadTriggerClient | None = None,
) -> CiJobHandle | None:
    """在 Jenkins 资源任务成功后触发对应平台 Upload 任务。

    参数：
        platform: 当前资源平台。
        platform_settings: 含 ``upload_job`` 的平台配置。
        repo_dir: 已提交并推送的资源仓库目录。
        environ: 可选环境映射，缺省读取当前进程环境。
        client: 可选测试注入客户端，缺省创建真实 Jenkins 客户端。

    返回：
        本地运行返回 ``None``；Jenkins 触发成功返回队列句柄。

    异常：
        Jenkins 上下文不完整、凭据只配置一半、资源仓库无合法提交、Upload Job 未配置
        或 HTTP 触发失败时抛出 ``RuntimeError`` / ``ToolExecutionError``。

    约束与副作用：
        本地模式无网络副作用；Jenkins 模式只发 crumb 与一次参数化触发请求，不记录
        用户名或 Token。资源已经推送后触发失败仍向调用方抛错，由 Jenkins 显示失败。
    """
    environment = os.environ if environ is None else environ
    present_keys = [
        key for key in _JENKINS_CONTEXT_KEYS if environment.get(key, "").strip()
    ]
    if not present_keys:
        print("[auto_upload] 非 Jenkins 本地运行，跳过自动 Upload 触发", flush=True)
        return None
    missing_keys = [key for key in _JENKINS_CONTEXT_KEYS if key not in present_keys]
    if missing_keys:
        raise RuntimeError("Jenkins 自动触发环境缺少 " + "、".join(missing_keys))

    base_url = environment["JENKINS_URL"].strip()
    source_job = environment["JOB_NAME"].strip()
    source_build_no = _positive_build_number(
        environment["BUILD_NUMBER"],
        "BUILD_NUMBER",
    )
    upload_job = platform_settings.get("upload_job", "").strip()
    if not upload_job:
        raise RuntimeError("平台配置缺少 upload_job")
    resource_commit = read_git_head(repo_dir)
    request = build_upload_trigger_request(
        platform,
        resource_commit,
        source_job,
        source_build_no,
        upload_job,
    )
    active_client = client
    if active_client is None:
        active_client = _create_trigger_client(base_url, environment)
    handle = active_client.trigger_parameterized_with_crumb(request)
    print(
        f"[auto_upload] 已触发 Upload：job={upload_job} queue={handle.queue_id} "
        f"platform={platform.value} commit={resource_commit} "
        f"source={source_job}#{source_build_no}",
        flush=True,
    )
    return handle
