"""资源任务完成后的 Jenkins Upload 自动触发请求。

本模块只构造结构化 ``CiJobRequest``，明确携带平台、固定 BuildRes 提交、来源任务和
来源构建号。它不读取环境、不执行 HTTP、不触发真实 Jenkins。
"""

from __future__ import annotations

import re

from core.platforms import BuildPlatform
from ports.ci import CiJobRequest

_GIT_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_INT32_MAX = 2**31 - 1


def _validate_single_line(value: object, *, field_name: str) -> str:
    """校验 Jenkins 任务名或提交为非空单行文本。

    参数：
        value: 待校验值。
        field_name: 错误消息字段名。

    返回：
        原字符串。

    异常：
        非字符串、空值或含控制换行时抛出 ``TypeError`` / ``ValueError``。

    约束与副作用：
        纯内存校验。
    """
    if not isinstance(value, str):
        raise TypeError(f"{field_name} 必须是字符串")
    if not value or any(character in value for character in "\t\r\n"):
        raise ValueError(f"{field_name} 必须是非空单行字符串")
    return value


def build_upload_trigger_request(
    platform: BuildPlatform,
    resource_commit: str,
    source_job: str,
    source_build_no: int,
    upload_job: str,
) -> CiJobRequest:
    """构造自动 Upload 参数化任务请求。

    参数：
        platform: Android、iOS 或微信 WebGL。
        resource_commit: 完整小写 BuildRes Git 提交 SHA。
        source_job: 触发 Upload 的资源构建任务名。
        source_build_no: 触发 Upload 的资源构建号。
        upload_job: 目标 Jenkins Upload 任务名。

    返回：
        含固定四个结构化参数和确定性幂等键的 ``CiJobRequest``。

    异常：
        其他平台、非法提交、构建号非正 Int32 或任务名非法时抛出异常。

    约束与副作用：
        纯内存构造，不访问 Jenkins；``BUILD_DEC`` 不参与请求身份。
    """
    if platform not in (BuildPlatform.ANDROID, BuildPlatform.IOS, BuildPlatform.WEBGL):
        raise ValueError("自动 Upload 只支持 Android、iOS、微信 WebGL")
    commit = _validate_single_line(resource_commit, field_name="RESOURCE_COMMIT")
    if _GIT_COMMIT_PATTERN.fullmatch(commit) is None:
        raise ValueError("RESOURCE_COMMIT 必须是完整小写 Git 提交 SHA")
    if (
        not isinstance(source_build_no, int)
        or isinstance(source_build_no, bool)
        or source_build_no <= 0
        or source_build_no > _INT32_MAX
    ):
        raise ValueError("SOURCE_BUILD_NO 必须是正 Int32")
    source_job_name = _validate_single_line(source_job, field_name="SOURCE_JOB")
    upload_job_name = _validate_single_line(upload_job, field_name="upload_job")
    parameters = (
        ("PLATFORM", platform.value),
        ("RESOURCE_COMMIT", commit),
        ("SOURCE_JOB", source_job_name),
        ("SOURCE_BUILD_NO", str(source_build_no)),
    )
    idempotency_key = (
        f"hotupdate:{platform.value}:{upload_job_name}:{source_job_name}:"
        f"{source_build_no}:{commit}"
    )
    request = CiJobRequest(upload_job_name, parameters, idempotency_key)
    return request
