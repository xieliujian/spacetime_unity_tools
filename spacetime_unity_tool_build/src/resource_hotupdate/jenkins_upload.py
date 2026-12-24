"""Jenkins Upload 任务的环境解析与审计输出。

本模块把 Jenkins 参数和平台配置转换为 ``GitPublishRequest``，并把发布结果整理成
Jenkins 描述行与控制台摘要。它不直接访问 Jenkins、GitHub 或文件系统，实际 Git 发布
由专用入口脚本注入适配器执行。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from core.platforms import BuildPlatform
from ports.git_repository import GitBranchRef, GitCommitRef

from resource_hotupdate.git_publish import GitPublishResult, GitPublishRequest
from resource_hotupdate.release_metadata import ReleaseMetadata, ReleaseTriggerMode

_ALLOWED_PLATFORM_NAMES = {
    "android": BuildPlatform.ANDROID,
    "ios": BuildPlatform.IOS,
    "webgl": BuildPlatform.WEBGL,
}
_PLATFORM_LABELS = {
    BuildPlatform.ANDROID: "Android",
    BuildPlatform.IOS: "iOS",
    BuildPlatform.WEBGL: "微信小游戏",
}
_INT32_MAX = 2**31 - 1
_REQUIRED_CONFIG_FIELDS = (
    "resource_repo",
    "cdn_repo",
    "publish_state_repo",
    "upload_job",
    "hotupdate_branch",
)


@dataclass(frozen=True, slots=True)
class PlatformUploadConfig:
    """一个移动平台的 Jenkins Upload 仓库与任务配置。"""

    platform: BuildPlatform
    buildres_repo: str
    cdn_repo: str
    publish_state_repo: str
    upload_job: str
    branch: str

    def __post_init__(self) -> None:
        """校验平台与配置文本非空。"""
        if self.platform not in _ALLOWED_PLATFORM_NAMES.values():
            raise ValueError("Upload 配置只支持 Android、iOS、WebGL")
        fields = (
            ("buildres_repo", self.buildres_repo),
            ("cdn_repo", self.cdn_repo),
            ("publish_state_repo", self.publish_state_repo),
            ("upload_job", self.upload_job),
            ("branch", self.branch),
        )
        for field_name, value in fields:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Upload 配置 {field_name} 不得为空")


def _positive_int(value: str, *, field_name: str) -> int:
    """把十进制环境文本解析为正 Int32。

    参数：
        value: 已去除首尾空白的文本。
        field_name: 环境变量语义名。

    返回：
        正 Int32 整数。

    异常：
        非十进制正数或超出 Int32 时抛出 ``ValueError``。

    约束与副作用：
        纯内存解析，不接受符号、十六进制或布尔文本。
    """
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"{field_name} 必须是正整数")
    parsed = int(value)
    if parsed <= 0 or parsed > _INT32_MAX:
        raise ValueError(f"{field_name} 必须是正 Int32")
    return parsed


def load_platform_upload_config(
    platform_name: str,
    settings: Mapping[str, str],
) -> PlatformUploadConfig:
    """从平台配置表构造 Upload 专用配置。

    参数：
        platform_name: ``android`` 或 ``ios``。
        settings: ``platforms.toml`` 对应平台的字符串字段。

    返回：
        校验后的 ``PlatformUploadConfig``。

    异常：
        平台不支持或缺少任一 Upload 字段时抛出 ``ValueError``。

    约束与副作用：
        纯内存读取，不访问网络或修改配置。
    """
    platform = _ALLOWED_PLATFORM_NAMES.get(platform_name.strip().lower())
    if platform is None:
        raise ValueError(f"Upload 平台不受支持: {platform_name}")
    for field_name in _REQUIRED_CONFIG_FIELDS:
        field_value = settings.get(field_name)
        if not isinstance(field_value, str) or not field_value.strip():
            raise ValueError(f"Upload 配置缺少 {field_name}")
    config = PlatformUploadConfig(
        platform=platform,
        buildres_repo=settings["resource_repo"].strip(),
        cdn_repo=settings["cdn_repo"].strip(),
        publish_state_repo=settings["publish_state_repo"].strip(),
        upload_job=settings["upload_job"].strip(),
        branch=settings["hotupdate_branch"].strip(),
    )
    return config


def parse_upload_request(
    environ: Mapping[str, str],
    config: PlatformUploadConfig,
    workspace_root: Path,
) -> GitPublishRequest:
    """严格解析 Jenkins Upload 环境并绑定不可变 Git 发布请求。

    参数：
        environ: Jenkins 构建环境变量或测试替身。
        config: 当前任务配置的平台仓库与 Upload 任务名。
        workspace_root: 临时克隆根目录。

    返回：
        可直接交给 ``publish_git_release`` 的固定请求。

    异常：
        平台不一致、提交非法、Source 字段不配对、Upload 身份缺失或 BuildRes/仓库
        地址非法时抛出 ``TypeError`` / ``ValueError``。

    约束与副作用：
        纯内存解析；不读取进程环境、不创建目录，也不访问 Git 或 Jenkins。
    """
    if not isinstance(config, PlatformUploadConfig):
        raise TypeError("config 必须是 PlatformUploadConfig")
    job_platform_name = environ.get("RES_PLATFORM", "").strip().lower()
    explicit_platform_name = environ.get("PLATFORM", "").strip().lower()
    config_platform_name = config.platform.value
    if job_platform_name != config_platform_name:
        raise ValueError("RES_PLATFORM 与 Upload 平台配置不一致")
    if explicit_platform_name != config_platform_name:
        raise ValueError("PLATFORM 参数与 Upload 平台配置不一致")

    commit = environ.get("RESOURCE_COMMIT", "").strip()
    buildres = GitCommitRef(config.buildres_repo, commit)
    upload_job = environ.get("JOB_NAME", "").strip()
    if not upload_job:
        raise ValueError("JOB_NAME 必须存在")
    if upload_job != config.upload_job:
        raise ValueError("JOB_NAME 与 Upload 任务配置不一致")
    upload_build_no = _positive_int(
        environ.get("BUILD_NUMBER", "").strip(),
        field_name="BUILD_NUMBER",
    )

    source_job = environ.get("SOURCE_JOB", "").strip()
    source_build_text = environ.get("SOURCE_BUILD_NO", "").strip()
    has_source_job = bool(source_job)
    has_source_build_no = bool(source_build_text)
    if has_source_job != has_source_build_no:
        raise ValueError("SOURCE_JOB 与 SOURCE_BUILD_NO 必须同时存在或同时为空")
    if has_source_job:
        trigger_mode = ReleaseTriggerMode.AUTOMATIC
        source_build_no: int | None = _positive_int(
            source_build_text,
            field_name="SOURCE_BUILD_NO",
        )
        parsed_source_job: str | None = source_job
    else:
        trigger_mode = ReleaseTriggerMode.MANUAL
        source_build_no = None
        parsed_source_job = None

    request = GitPublishRequest(
        platform=config.platform,
        buildres=buildres,
        cdn=GitBranchRef(config.cdn_repo, config.branch),
        state=GitBranchRef(config.publish_state_repo, config.branch),
        workspace_root=workspace_root,
        trigger_mode=trigger_mode,
        source_job=parsed_source_job,
        source_build_no=source_build_no,
        upload_job=upload_job,
        upload_build_no=upload_build_no,
    )
    return request


def _format_source(metadata: ReleaseMetadata) -> str:
    """格式化自动或手动来源身份，供描述行复用。

    参数：
        metadata: 当前发布元数据。

    返回：
        自动模式为任务名与构建号，手动模式为 ``manual``。

    异常：
        无。

    约束与副作用：
        纯字符串格式化，不访问环境。
    """
    if metadata.source_job is not None and metadata.source_build_no is not None:
        return f"{metadata.source_job}#{metadata.source_build_no}"
    return "manual"


def _format_history_source(
    source_job: str | None, source_build_no: int | None
) -> str:
    """生成适合 Jenkins 构建历史窄栏的简短来源标识。

    参数：
        source_job: 触发上传的完整 Jenkins 任务名。
        source_build_no: 来源任务构建号。

    返回：
        自动上传时去掉平台资源任务公共前缀，保留模块名和构建号；
        手工上传返回“手工上传”；其他任务名使用完整名称。

    异常：
        无。

    约束与副作用：
        纯字符串格式化；完整任务名仍由元数据和结构化控制台行保存。
    """
    if source_job is None or source_build_no is None:
        return "手工上传"
    for platform_label in ("Android", "iOS", "WeChat"):
        prefix = f"spacetime_template_{platform_label}_Res_"
        if source_job.startswith(prefix):
            return f"{source_job[len(prefix):]}#{source_build_no}"
    return f"{source_job}#{source_build_no}"


def format_result_line(result: GitPublishResult) -> str:
    """生成 Jenkins description-setter 捕获的高亮成功描述。

    参数：
        result: 已完成的 Git 发布结果。

    返回：
        以绿色勾号突出显示来源模块构建号，并包含平台、版本、完整 BuildRes SHA 和
        Source/Upload 身份的中文摘要。

    异常：
        非 ``GitPublishResult`` 时抛出 ``TypeError``。

    约束与副作用：
        纯内存格式化，不包含凭据或临时目录。
    """
    if not isinstance(result, GitPublishResult):
        raise TypeError("result 必须是 GitPublishResult")
    metadata = result.metadata
    platform_label = _PLATFORM_LABELS[metadata.platform]
    reuse_text = "，复用已有版本" if result.reused_existing else ""
    source_text = _format_source(metadata)
    history_source = _format_history_source(
        metadata.source_job, metadata.source_build_no
    )
    line = (
        f"✅ {history_source}；成功：{platform_label} {metadata.version_dir}，"
        f"FileListNo={metadata.file_list_no}{reuse_text}，"
        f"BuildRes={metadata.buildres_commit}，"
        f"Source={source_text}，"
        f"Upload={metadata.upload_job}#{metadata.upload_build_no}"
    )
    return line


def format_failure_line(
    metadata: ReleaseMetadata,
    *,
    cdn_commit: str | None = None,
) -> str:
    """生成保留既定版本身份并高亮来源的 Jenkins 失败描述。

    参数：
        metadata: 已生成版本号与来源记录的发布元数据。
        cdn_commit: 已推送到 CDN 的提交；尚未推送时为空。

    返回：
        以红色叉号突出显示来源模块构建号，并包含平台、版本、完整 BuildRes 提交、来源
        和可选 CDN 提交的中文摘要。

    异常：
        非 ``ReleaseMetadata`` 时抛出 ``TypeError``。

    约束与副作用：
        纯内存格式化；不把底层异常细节或凭据写入 Jenkins 标题。
    """
    if not isinstance(metadata, ReleaseMetadata):
        raise TypeError("metadata 必须是 ReleaseMetadata")
    platform_label = _PLATFORM_LABELS[metadata.platform]
    source_text = _format_source(metadata)
    history_source = _format_history_source(
        metadata.source_job, metadata.source_build_no
    )
    cdn_text = f"，CDN提交={cdn_commit}" if cdn_commit is not None else ""
    line = (
        f"❌ {history_source}；失败：{platform_label} {metadata.version_dir}，"
        f"FileListNo={metadata.file_list_no}{cdn_text}，"
        f"BuildRes={metadata.buildres_commit}，"
        f"Source={source_text}，"
        f"Upload={metadata.upload_job}#{metadata.upload_build_no}"
    )
    return line


def format_request_failure_line(request: GitPublishRequest) -> str:
    """生成尚未分配版本时仍高亮来源的 Jenkins 失败描述。

    参数：
        request: 已通过参数校验的 Git 发布请求。

    返回：
        以红色叉号突出显示来源模块构建号，并包含平台、BuildRes 提交、Source 与 Upload
        身份的失败摘要。

    异常：
        非 ``GitPublishRequest`` 时抛出 ``TypeError``。

    约束与副作用：
        纯内存格式化，不猜测尚未生成的 ``FileListNo`` 或版本目录。
    """
    if not isinstance(request, GitPublishRequest):
        raise TypeError("request 必须是 GitPublishRequest")
    platform_label = _PLATFORM_LABELS[request.platform]
    if request.source_job is not None and request.source_build_no is not None:
        source_text = f"{request.source_job}#{request.source_build_no}"
    else:
        source_text = "manual"
    history_source = _format_history_source(
        request.source_job, request.source_build_no
    )
    line = (
        f"❌ {history_source}；失败：{platform_label} Upload#{request.upload_build_no}，"
        f"BuildRes={request.buildres.commit}，"
        f"Source={source_text}，"
        f"Upload={request.upload_job}#{request.upload_build_no}"
    )
    return line


def format_console_lines(result: GitPublishResult) -> tuple[str, ...]:
    """生成结构化 Jenkins 控制台摘要。

    参数：
        result: 已完成的 Git 发布结果。

    返回：
        每行一个 ``key=value`` 的确定性元组，记录全部来源、变化和提交。

    异常：
        非 ``GitPublishResult`` 时抛出 ``TypeError``。

    约束与副作用：
        纯内存格式化，不输出文件内容或凭据。
    """
    if not isinstance(result, GitPublishResult):
        raise TypeError("result 必须是 GitPublishResult")
    metadata = result.metadata
    changes = result.changes
    lines = (
        f"platform={metadata.platform.value}",
        f"trigger_mode={metadata.trigger_mode.value}",
        f"file_list_no={metadata.file_list_no}",
        f"version_dir={metadata.version_dir}",
        f"buildres_commit={metadata.buildres_commit}",
        f"source_job={metadata.source_job or ''}",
        f"source_build_no={metadata.source_build_no or ''}",
        f"upload_job={metadata.upload_job}",
        f"upload_build_no={metadata.upload_build_no}",
        f"added={len(changes.added)}",
        f"changed={len(changes.changed)}",
        f"unchanged={len(changes.unchanged)}",
        f"removed={len(changes.removed)}",
        f"cdn_commit={result.cdn_commit}",
        f"state_commit={result.state_commit or ''}",
        f"state_published={str(result.state_published).lower()}",
        f"reused_existing={str(result.reused_existing).lower()}",
    )
    return lines
