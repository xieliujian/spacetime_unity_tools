"""验证 Jenkins Upload 环境解析、来源约束和控制台审计输出。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from compatibility.file_list_dto import create_file_list_row
from core.platforms import BuildPlatform
from resource_hotupdate.git_publish import GitPublishResult
from resource_hotupdate.jenkins_upload import (
    PlatformUploadConfig,
    format_console_lines,
    format_failure_line,
    format_request_failure_line,
    format_result_line,
    load_platform_upload_config,
    parse_upload_request,
)
from resource_hotupdate.publisher import FileChangeSet
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.release_metadata import ReleaseMetadata, ReleaseTriggerMode

_COMMIT = "a" * 40


def _settings() -> dict[str, str]:
    """构造指向本地测试路径的平台上传配置。"""
    return {
        "resource_repo": "C:/remotes/res_android.git",
        "cdn_repo": "C:/remotes/res_cdn.git",
        "publish_state_repo": "C:/remotes/res_publish_state.git",
        "upload_job": "spacetime_template_Android_Res_Upload",
        "hotupdate_branch": "main",
    }


def _config() -> PlatformUploadConfig:
    """加载 Android 自动上传所需配置。"""
    config = load_platform_upload_config("android", _settings())
    return config


def _automatic_environment(tmp_path: Path) -> dict[str, str]:
    """构造自动 Upload Jenkins 环境变量。"""
    return {
        "RES_PLATFORM": "android",
        "PLATFORM": "android",
        "RESOURCE_COMMIT": _COMMIT,
        "SOURCE_JOB": "spacetime_template_Android_Res_UI",
        "SOURCE_BUILD_NO": "1119",
        "JOB_NAME": "spacetime_template_Android_Res_Upload",
        "BUILD_NUMBER": "2770",
    }


def test_parse_upload_request_builds_automatic_git_publish_request(
    tmp_path: Path,
) -> None:
    """验证自动 Upload 绑定固定 BuildRes 提交、来源任务和 Upload 构建号。"""
    request = parse_upload_request(
        _automatic_environment(tmp_path),
        _config(),
        tmp_path / "work",
    )

    assert request.platform is BuildPlatform.ANDROID
    assert request.buildres.repo_url == "C:/remotes/res_android.git"
    assert request.buildres.commit == _COMMIT
    assert request.cdn.repo_url == "C:/remotes/res_cdn.git"
    assert request.state.repo_url == "C:/remotes/res_publish_state.git"
    assert request.trigger_mode is ReleaseTriggerMode.AUTOMATIC
    assert request.source_job == "spacetime_template_Android_Res_UI"
    assert request.source_build_no == 1119
    assert request.upload_job == "spacetime_template_Android_Res_Upload"
    assert request.upload_build_no == 2770


def test_parse_upload_request_allows_manual_mode_with_explicit_commit(
    tmp_path: Path,
) -> None:
    """验证手动 Upload 可以省略 Source 字段但仍要求明确资源提交。"""
    environment = _automatic_environment(tmp_path)
    environment.pop("SOURCE_JOB")
    environment.pop("SOURCE_BUILD_NO")

    request = parse_upload_request(environment, _config(), tmp_path / "work")

    assert request.trigger_mode is ReleaseTriggerMode.MANUAL
    assert request.source_job is None
    assert request.source_build_no is None
    assert request.buildres.commit == _COMMIT


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ({"PLATFORM": "ios"}, "PLATFORM"),
        ({"RESOURCE_COMMIT": "abc123"}, "Git 提交 SHA"),
        ({"JOB_NAME": "wrong-upload-job"}, "JOB_NAME"),
        ({"SOURCE_JOB": ""}, "SOURCE_JOB"),
        ({"SOURCE_BUILD_NO": "0"}, "SOURCE_BUILD_NO"),
        ({"BUILD_NUMBER": "0"}, "BUILD_NUMBER"),
    ],
)
def test_parse_upload_request_rejects_incomplete_or_mismatched_identity(
    tmp_path: Path,
    updates: dict[str, str],
    expected: str,
) -> None:
    """验证平台、提交、来源配对和 Upload 构建号异常时在发布前失败。"""
    environment = _automatic_environment(tmp_path)
    environment.update(updates)

    with pytest.raises((TypeError, ValueError), match=expected):
        parse_upload_request(environment, _config(), tmp_path / "work")


def test_upload_audit_output_contains_all_jenkins_source_fields(tmp_path: Path) -> None:
    """验证控制台摘要和描述行记录平台、版本、三个提交及全部来源字段。"""
    request = parse_upload_request(
        _automatic_environment(tmp_path),
        _config(),
        tmp_path / "work",
    )
    metadata = ReleaseMetadata(
        platform=BuildPlatform.ANDROID,
        file_list_no=7,
        trigger_mode=ReleaseTriggerMode.AUTOMATIC,
        source_job="spacetime_template_Android_Res_UI",
        source_build_no=1119,
        buildres_commit=_COMMIT,
        upload_job=request.upload_job,
        upload_build_no=2770,
    )
    manifest = _manifest()
    result = GitPublishResult(
        metadata=metadata,
        changes=FileChangeSet(
            added=("audio/new.bank",),
            changed=("ui/login.assetbundle",),
            unchanged=(),
            removed=("audio/old.bank",),
        ),
        manifest=manifest,
        cdn_base_commit="1" * 40,
        state_base_commit="2" * 40,
        cdn_commit="3" * 40,
        state_commit="4" * 40,
        state_published=True,
    )

    description = format_result_line(result)
    console = "\n".join(format_console_lines(result))

    assert description.startswith("来源：UI#1119；成功：Android version_7")
    assert "FileListNo=7" in description
    assert f"BuildRes={_COMMIT}" in description
    assert "Source=spacetime_template_Android_Res_UI#1119" in description
    assert "Upload=spacetime_template_Android_Res_Upload#2770" in description
    for expected in (
        "platform=android",
        "file_list_no=7",
        f"buildres_commit={_COMMIT}",
        "source_job=spacetime_template_Android_Res_UI",
        "source_build_no=1119",
        "upload_job=spacetime_template_Android_Res_Upload",
        "upload_build_no=2770",
        f"cdn_commit={'3' * 40}",
        f"state_commit={'4' * 40}",
        "added=1",
        "changed=1",
        "unchanged=0",
        "removed=1",
    ):
        assert expected in console


def test_upload_config_requires_all_mobile_repository_fields() -> None:
    """验证 Upload 配置缺少 CDN 或状态仓库时拒绝启动。"""
    settings = _settings()
    settings.pop("cdn_repo")

    with pytest.raises(ValueError, match="cdn_repo"):
        load_platform_upload_config("android", settings)


def test_upload_failure_line_keeps_version_and_source_identity() -> None:
    """验证 CDN 已推送但状态同步失败时描述行仍记录版本与全部来源。"""
    metadata = ReleaseMetadata(
        platform=BuildPlatform.ANDROID,
        file_list_no=7,
        trigger_mode=ReleaseTriggerMode.AUTOMATIC,
        source_job="spacetime_template_Android_Res_UI",
        source_build_no=1119,
        buildres_commit=_COMMIT,
        upload_job="spacetime_template_Android_Res_Upload",
        upload_build_no=2770,
    )

    line = format_failure_line(metadata, cdn_commit="3" * 40)

    assert line.startswith("来源：UI#1119；失败：Android version_7")
    assert "FileListNo=7" in line
    assert f"BuildRes={_COMMIT}" in line
    assert "Source=spacetime_template_Android_Res_UI#1119" in line
    assert "Upload=spacetime_template_Android_Res_Upload#2770" in line
    assert f"CDN提交={'3' * 40}" in line


def test_request_failure_line_keeps_identity_before_version_allocation(
    tmp_path: Path,
) -> None:
    """验证普通发布失败尚未分配版本时仍输出请求平台、提交和来源身份。"""
    request = parse_upload_request(
        _automatic_environment(tmp_path),
        _config(),
        tmp_path / "work",
    )

    line = format_request_failure_line(request)

    assert line.startswith("来源：UI#1119；失败：Android Upload#2770")
    assert f"BuildRes={_COMMIT}" in line
    assert "Source=spacetime_template_Android_Res_UI#1119" in line
    assert "Upload=spacetime_template_Android_Res_Upload#2770" in line


def _manifest() -> HotUpdateFileList:
    """构造只有一条记录的当前版本清单供审计输出测试使用。"""
    row = create_file_list_row(
        file_name="ui/login.assetbundle",
        file_version=7,
        file_size=1,
        file_md5=hashlib.md5(b"x").hexdigest(),
        file_url="version_7/ui/login.assetbundle",
        subpackage_flag=0,
    )
    return HotUpdateFileList(file_list_no=7, rows=(row,))
