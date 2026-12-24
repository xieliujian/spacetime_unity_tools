"""验证版本目录、入口路径和上传来源元数据。"""

import json

import pytest

from core.platforms import BuildPlatform
from resource_hotupdate.layout import (
    entry_path,
    manifest_path,
    metadata_path,
    object_url,
    version_directory_path,
)
from resource_hotupdate.release_metadata import (
    ReleaseMetadata,
    ReleaseTriggerMode,
)


def test_layout_uses_platform_version_directory_and_entry() -> None:
    """验证发布路径固定为 android/ios 下的 version_N 目录。"""
    assert version_directory_path(BuildPlatform.ANDROID, 12) == "android/version_12"
    assert manifest_path(BuildPlatform.IOS, 3) == "ios/version_3/file_list.txt.zip"
    assert metadata_path(BuildPlatform.ANDROID, 12) == "android/version_12/release.json"
    assert entry_path(BuildPlatform.IOS) == "versions/ios/entry.json"
    assert version_directory_path(BuildPlatform.WEBGL, 5) == "wechat/version_5"
    assert entry_path(BuildPlatform.WEBGL) == "versions/wechat/entry.json"
    assert object_url(BuildPlatform.ANDROID, 12, "ui/空 格.assetbundle") == (
        "version_12/ui/%E7%A9%BA%20%E6%A0%BC.assetbundle"
    )
    with pytest.raises(ValueError):
        version_directory_path(BuildPlatform.WINDOWS, 1)


@pytest.mark.parametrize(
    "path",
    (
        "external_file_list.txt",
        "EXTERNAL_FILE_LIST.TXT.TMP",
        "WritingBin.txt",
        "writingbin.TXT.tmp",
        "hotupdate_active_version.txt",
        "HOTUPDATE_ACTIVE_VERSION.TXT.TMP",
        "WritingBin.txt/ui.assetbundle",
        "config/item.HOTUPDATE.INSTALL.TMP",
        "ui/folder.hotupdate.install.tmp/asset.bundle",
    ),
)
def test_object_url_rejects_runtime_reserved_paths(path: str) -> None:
    """验证发布 URL 与 Core 使用相同的大小写不敏感保留路径规则。"""
    with pytest.raises(ValueError, match="保留名称"):
        object_url(BuildPlatform.ANDROID, 12, path)


@pytest.mark.parametrize(
    "path",
    (
        "ui/WritingBin.txt",
        "WritingBin.txt.backup",
        "config/item.hotupdate.install.tmp.zip",
    ),
)
def test_object_url_allows_non_reserved_companion_names(path: str) -> None:
    """验证仅根目标准确元数据名和准确暂存后缀被保留，不误伤近似名称。"""
    encoded = object_url(BuildPlatform.ANDROID, 12, path)
    assert encoded.startswith("version_12/")


def test_release_metadata_round_trips_automatic_source_records() -> None:
    """验证自动上传来源字段确定性输出并可严格恢复。"""
    metadata = ReleaseMetadata(
        platform=BuildPlatform.ANDROID,
        file_list_no=2770,
        trigger_mode=ReleaseTriggerMode.AUTOMATIC,
        source_job="SE_Trunk_Default_Default_Android_Res_UI",
        source_build_no=1119,
        buildres_commit="a" * 40,
        upload_job="SE_Trunk_Default_Default_Android_Res_Upload",
        upload_build_no=2770,
    )
    encoded = metadata.to_json_bytes()
    decoded = ReleaseMetadata.from_json_bytes(encoded)
    assert decoded == metadata
    assert encoded == metadata.to_json_bytes()
    assert json.loads(encoded)["version_dir"] == "version_2770"


def test_release_metadata_requires_complete_automatic_source_and_valid_commit() -> None:
    """验证自动上传缺少来源或提交不是完整 SHA 时失败。"""
    with pytest.raises(ValueError):
        ReleaseMetadata(
            platform=BuildPlatform.ANDROID,
            file_list_no=2,
            trigger_mode=ReleaseTriggerMode.AUTOMATIC,
            source_job=None,
            source_build_no=None,
            buildres_commit="a" * 40,
            upload_job="upload",
            upload_build_no=2,
        )
    with pytest.raises(ValueError):
        ReleaseMetadata(
            platform=BuildPlatform.IOS,
            file_list_no=2,
            trigger_mode=ReleaseTriggerMode.MANUAL,
            source_job=None,
            source_build_no=None,
            buildres_commit="abc123",
            upload_job="upload",
            upload_build_no=2,
        )


def test_release_metadata_allows_manual_upload_without_resource_task_fields() -> None:
    """验证手动上传记录 manual、空来源任务和明确 BuildRes 提交。"""
    metadata = ReleaseMetadata(
        platform=BuildPlatform.IOS,
        file_list_no=8,
        trigger_mode=ReleaseTriggerMode.MANUAL,
        source_job=None,
        source_build_no=None,
        buildres_commit="b" * 64,
        upload_job="manual-upload",
        upload_build_no=8,
    )
    assert ReleaseMetadata.from_json_bytes(metadata.to_json_bytes()) == metadata
