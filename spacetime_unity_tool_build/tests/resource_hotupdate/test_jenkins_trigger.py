"""验证资源任务完成后的 Upload 自动触发请求构造。"""

import pytest

from core.platforms import BuildPlatform
from resource_hotupdate.jenkins_trigger import build_upload_trigger_request

_COMMIT = "b" * 40


def test_build_upload_trigger_request_carries_exact_identity() -> None:
    """验证自动触发使用结构化参数传递平台、提交和 Source 构建身份。"""
    request = build_upload_trigger_request(
        BuildPlatform.ANDROID,
        _COMMIT,
        "spacetime_template_Android_Res_UI",
        1119,
        "spacetime_template_Android_Res_Upload",
    )

    assert request.job_name == "spacetime_template_Android_Res_Upload"
    assert request.parameters == (
        ("PLATFORM", "android"),
        ("RESOURCE_COMMIT", _COMMIT),
        ("SOURCE_JOB", "spacetime_template_Android_Res_UI"),
        ("SOURCE_BUILD_NO", "1119"),
    )
    assert request.idempotency_key == (
        "hotupdate:android:spacetime_template_Android_Res_Upload:"
        "spacetime_template_Android_Res_UI:1119:"
        + _COMMIT
    )


def test_build_upload_trigger_request_rejects_windows_or_bad_build_number() -> None:
    """验证 Windows 和非法来源构建号不能生成自动 Upload 请求。"""
    with pytest.raises(ValueError):
        build_upload_trigger_request(
            BuildPlatform.WINDOWS,
            _COMMIT,
            "resource-job",
            1,
            "upload-job",
        )
    with pytest.raises(ValueError):
        build_upload_trigger_request(
            BuildPlatform.IOS,
            _COMMIT,
            "resource-job",
            0,
            "upload-job",
        )
