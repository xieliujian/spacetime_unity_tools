"""资源热更新版本来源元数据模型。

元数据写入 CDN 仓库的 ``{platform}/version_N/release.json``，结构化记录应用或手动
上传、BuildRes 提交、版本号以及 Jenkins 来源任务。模块只处理 JSON 编解码，
不访问 GitHub、Jenkins 或文件系统。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import cast

from core.manifest_codec import canonical_json_bytes
from core.platforms import BuildPlatform

from resource_hotupdate.layout import version_directory_name

_ALLOWED_PLATFORMS = (BuildPlatform.ANDROID, BuildPlatform.IOS, BuildPlatform.WEBGL)
_INT32_MAX = 2**31 - 1
_GIT_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_RELEASE_KEYS = {
    "platform",
    "file_list_no",
    "version_dir",
    "trigger_mode",
    "source_job",
    "source_build_no",
    "buildres_commit",
    "upload_job",
    "upload_build_no",
}


class ReleaseTriggerMode(str, Enum):
    """资源发布任务的触发方式。"""

    AUTOMATIC = "automatic"
    MANUAL = "manual"


def _validate_job_name(value: object, *, field_name: str, allow_none: bool) -> str | None:
    """校验 Jenkins 任务名。

    参数：
        value: 待校验任务名。
        field_name: 错误消息字段名。
        allow_none: 是否允许缺失。

    返回：
        合法任务名或 ``None``。

    异常：
        类型为空或包含控制字符时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not value or any(char in value for char in "\r\n\t"):
        raise ValueError(f"{field_name} 必须是非空单行字符串")
    return value


def _validate_optional_build_no(value: object, *, field_name: str) -> int | None:
    """校验可选 Jenkins 构建号。

    参数：
        value: 待校验构建号。
        field_name: 错误消息字段名。

    返回：
        合法正整数或 ``None``。

    异常：
        非正整数或超出 Int32 时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0 or value > _INT32_MAX:
        raise ValueError(f"{field_name} 必须是正 Int32 或 null")
    return value


@dataclass(frozen=True, slots=True)
class ReleaseMetadata:
    """单个资源热更版本的不可变来源记录。"""

    platform: BuildPlatform
    file_list_no: int
    trigger_mode: ReleaseTriggerMode
    source_job: str | None
    source_build_no: int | None
    buildres_commit: str
    upload_job: str
    upload_build_no: int

    def __post_init__(self) -> None:
        """校验平台、版本、来源组合、提交和 Upload 信息。"""
        if self.platform not in _ALLOWED_PLATFORMS:
            raise ValueError(f"资源热更新不支持平台: {self.platform!r}")
        if (
            not isinstance(self.file_list_no, int)
            or isinstance(self.file_list_no, bool)
            or self.file_list_no <= 0
            or self.file_list_no > _INT32_MAX
        ):
            raise ValueError("file_list_no 必须是正 Int32")
        if not isinstance(self.trigger_mode, ReleaseTriggerMode):
            raise ValueError("trigger_mode 必须是 ReleaseTriggerMode")
        source_job = _validate_job_name(
            self.source_job,
            field_name="source_job",
            allow_none=self.trigger_mode is ReleaseTriggerMode.MANUAL,
        )
        source_build_no = _validate_optional_build_no(
            self.source_build_no,
            field_name="source_build_no",
        )
        has_source_job = source_job is not None
        has_source_build_no = source_build_no is not None
        if has_source_job != has_source_build_no:
            raise ValueError("source_job 与 source_build_no 必须同时存在或同时为空")
        if self.trigger_mode is ReleaseTriggerMode.AUTOMATIC and not has_source_job:
            raise ValueError("automatic 上传必须记录 SOURCE_JOB 与 SOURCE_BUILD_NO")
        if (
            not isinstance(self.buildres_commit, str)
            or _GIT_COMMIT_PATTERN.fullmatch(self.buildres_commit) is None
        ):
            raise ValueError("buildres_commit 必须是完整的小写 Git 提交 SHA")
        upload_job = _validate_job_name(
            self.upload_job,
            field_name="upload_job",
            allow_none=False,
        )
        if upload_job is None:
            raise ValueError("upload_job 必须存在")
        upload_build_no = _validate_optional_build_no(
            self.upload_build_no,
            field_name="upload_build_no",
        )
        if upload_build_no is None:
            raise ValueError("upload_build_no 必须存在")

    @property
    def version_dir(self) -> str:
        """返回版本目录名。

        参数：
            无。

        返回：
            ``version_{FileListNo}``。

        异常：
            无；构造时已校验版本号。

        约束与副作用：
            纯属性计算。
        """
        directory_name = version_directory_name(self.file_list_no)
        return directory_name

    def to_dict(self) -> dict[str, object]:
        """转换为稳定键集合的 JSON 字典。

        参数：
            无。

        返回：
            用于确定性编码的字段字典。

        异常：
            无。

        约束与副作用：
            纯函数；``trigger_mode`` 输出稳定字符串值。
        """
        result: dict[str, object] = {
            "platform": self.platform.value,
            "file_list_no": self.file_list_no,
            "version_dir": self.version_dir,
            "trigger_mode": self.trigger_mode.value,
            "source_job": self.source_job,
            "source_build_no": self.source_build_no,
            "buildres_commit": self.buildres_commit,
            "upload_job": self.upload_job,
            "upload_build_no": self.upload_build_no,
        }
        return result

    def to_json_bytes(self) -> bytes:
        """编码为规范的 UTF-8 JSON bytes。

        参数：
            无。

        返回：
            按 key 排序、无 BOM 的确定性 JSON bytes。

        异常：
            JSON 编码失败时由标准库抛出。

        约束与副作用：
            纯内存编码。
        """
        encoded = canonical_json_bytes(self.to_dict())
        return encoded

    @classmethod
    def from_json_bytes(cls, data: bytes) -> "ReleaseMetadata":
        """从 JSON bytes 严格恢复来源记录。

        参数：
            data: UTF-8 JSON bytes。

        返回：
            校验通过的 ``ReleaseMetadata``。

        异常：
            非 bytes、非法 JSON、字段集合不一致、类型错误或字段非法时抛出
            ``ValueError``。

        约束与副作用：
            纯内存解析，不访问文件系统。
        """
        if not isinstance(data, bytes):
            raise ValueError("release metadata data 必须是 bytes")
        try:
            decoded = data.decode("utf-8")
            raw_object: object = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"release metadata JSON 非法: {exc}") from exc
        if not isinstance(raw_object, dict):
            raise ValueError("release metadata 顶层必须是对象")
        raw = cast(dict[str, object], raw_object)
        keys: set[str] = set(raw)
        if keys != _RELEASE_KEYS:
            raise ValueError("release metadata 字段集合不符合当前协议")
        platform_value = raw["platform"]
        trigger_value = raw["trigger_mode"]
        if not isinstance(platform_value, str) or not isinstance(trigger_value, str):
            raise ValueError("platform 与 trigger_mode 必须是字符串")
        try:
            platform = BuildPlatform(platform_value)
            trigger_mode = ReleaseTriggerMode(trigger_value)
        except ValueError as exc:
            raise ValueError(f"未知 platform 或 trigger_mode: {exc}") from exc
        file_list_no_value = raw["file_list_no"]
        source_build_no_value = raw["source_build_no"]
        upload_build_no_value = raw["upload_build_no"]
        source_job_value = raw["source_job"]
        buildres_commit_value = raw["buildres_commit"]
        upload_job_value = raw["upload_job"]
        version_dir_value = raw["version_dir"]
        if not isinstance(file_list_no_value, int) or isinstance(file_list_no_value, bool):
            raise ValueError("file_list_no 必须是整数")
        file_list_no = file_list_no_value
        if source_job_value is not None and not isinstance(source_job_value, str):
            raise ValueError("source_job 必须是字符串或 null")
        source_job = source_job_value
        if source_build_no_value is not None and (
            not isinstance(source_build_no_value, int) or isinstance(source_build_no_value, bool)
        ):
            raise ValueError("source_build_no 必须是整数或 null")
        source_build_no = source_build_no_value
        if not isinstance(buildres_commit_value, str) or not isinstance(upload_job_value, str):
            raise ValueError("buildres_commit 与 upload_job 必须是字符串")
        buildres_commit = buildres_commit_value
        upload_job = upload_job_value
        if not isinstance(upload_build_no_value, int) or isinstance(upload_build_no_value, bool):
            raise ValueError("upload_build_no 必须是整数")
        upload_build_no = upload_build_no_value
        if not isinstance(version_dir_value, str):
            raise ValueError("version_dir 必须是字符串")
        version_dir = version_dir_value
        metadata = cls(
            platform=platform,
            file_list_no=file_list_no,
            trigger_mode=trigger_mode,
            source_job=source_job,
            source_build_no=source_build_no,
            buildres_commit=buildres_commit,
            upload_job=upload_job,
            upload_build_no=upload_build_no,
        )
        if version_dir != metadata.version_dir:
            raise ValueError("version_dir 与 file_list_no 不一致")
        return metadata
