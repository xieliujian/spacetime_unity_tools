"""验证第一层离线增量发布、比较结果和来源记录。"""

import hashlib
import json
from pathlib import Path

import pytest

from compatibility.file_list_dto import create_file_list_row
from core.platforms import BuildPlatform
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.publisher import OfflinePublishRequest, publish_offline
from resource_hotupdate.release_metadata import ReleaseMetadata, ReleaseTriggerMode


def _write(path: Path, data: bytes) -> None:
    """写入测试资源。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _previous_manifest() -> HotUpdateFileList:
    """构造上一版本的完整比较基线。"""
    rows = (
        create_file_list_row(
            file_name="audio/old.bank",
            file_version=6,
            file_size=3,
            file_md5=hashlib.md5(b"old").hexdigest(),
            file_url="version_6/audio/old.bank",
            subpackage_flag=0,
        ),
        create_file_list_row(
            file_name="config/item.txt",
            file_version=6,
            file_size=20,
            file_md5=hashlib.md5(b"old-config").hexdigest(),
            file_url="version_6/config/item.txt.zip",
            subpackage_flag=0,
        ),
        create_file_list_row(
            file_name="ui/login.assetbundle",
            file_version=6,
            file_size=14,
            file_md5=hashlib.md5(b"bundle-content").hexdigest(),
            file_url="version_6/ui/login.assetbundle",
            subpackage_flag=0,
        ),
    )
    return HotUpdateFileList(file_list_no=6, rows=rows)


def _metadata() -> ReleaseMetadata:
    """构造自动上传来源元数据。"""
    return ReleaseMetadata(
        platform=BuildPlatform.ANDROID,
        file_list_no=7,
        trigger_mode=ReleaseTriggerMode.AUTOMATIC,
        source_job="SE_Trunk_Default_Default_Android_Res_UI",
        source_build_no=1119,
        buildres_commit="a" * 40,
        upload_job="SE_Trunk_Default_Default_Android_Res_Upload",
        upload_build_no=7,
    )


def test_offline_publish_writes_incremental_version_entry_and_state(tmp_path: Path) -> None:
    """验证离线发布只写变化对象并在完整清单中复用历史行。"""
    source = tmp_path / "build-res"
    _write(source / "config/item.txt", b"new-config")
    _write(source / "ui/login.assetbundle", b"bundle-content")
    _write(source / "audio/new.bank", b"new")
    cdn_root = tmp_path / "cdn"
    state_root = tmp_path / "state"
    _write(cdn_root / "android/version_6/ui/login.assetbundle", b"bundle-content")

    result = publish_offline(
        OfflinePublishRequest(
            metadata=_metadata(),
            source_dir=source,
            cdn_root=cdn_root,
            state_root=state_root,
            previous_file_list=_previous_manifest(),
        )
    )

    version_dir = cdn_root / "android" / "version_7"
    assert result.version_dir == version_dir
    assert not (version_dir / "ui/login.assetbundle").exists()
    assert (version_dir / "audio/new.bank").read_bytes() == b"new"
    assert not (version_dir / "audio/old.bank").exists()
    assert result.changes.added == ("audio/new.bank",)
    assert result.changes.changed == ("config/item.txt",)
    assert result.changes.unchanged == ("ui/login.assetbundle",)
    assert result.changes.removed == ("audio/old.bank",)
    manifest_rows = {row.file_name: row for row in result.snapshot.manifest.rows}
    assert manifest_rows["ui/login.assetbundle"].file_version == 6
    assert manifest_rows["ui/login.assetbundle"].file_url == "version_6/ui/login.assetbundle"
    assert manifest_rows["config/item.txt"].file_version == 7
    assert manifest_rows["config/item.txt"].file_url == "version_7/config/item.txt.zip"

    metadata_bytes = (version_dir / "release.json").read_bytes()
    assert ReleaseMetadata.from_json_bytes(metadata_bytes) == _metadata()
    assert metadata_bytes == _metadata().to_json_bytes()

    entry_data = json.loads((cdn_root / "versions/android/entry.json").read_text("utf-8"))
    assert entry_data == {
        "encoding": "utf-8",
        "file_list_base_url": "/hotupdate/android",
        "file_list_no": 7,
        "schema_version": 1,
    }
    state_manifest = state_root / "android/server_file_list.txt"
    assert state_manifest.read_bytes() == result.snapshot.manifest.to_bytes()
    assert result.state_manifest_path == state_manifest
    assert result.entry_path == cdn_root / "versions/android/entry.json"


def test_offline_publish_rejects_non_increasing_version_before_writing(tmp_path: Path) -> None:
    """验证旧比较基线版本不早于新版本时失败且不创建发布目录。"""
    source = tmp_path / "build-res"
    _write(source / "config/item.txt", b"new-config")
    cdn_root = tmp_path / "cdn"
    state_root = tmp_path / "state"
    metadata = ReleaseMetadata(
        platform=BuildPlatform.ANDROID,
        file_list_no=6,
        trigger_mode=ReleaseTriggerMode.MANUAL,
        source_job=None,
        source_build_no=None,
        buildres_commit="b" * 40,
        upload_job="manual-upload",
        upload_build_no=6,
    )
    with pytest.raises(ValueError):
        publish_offline(
            OfflinePublishRequest(
                metadata=metadata,
                source_dir=source,
                cdn_root=cdn_root,
                state_root=state_root,
                previous_file_list=_previous_manifest(),
            )
        )
    assert not (cdn_root / "android/version_6").exists()
    assert not (state_root / "android/server_file_list.txt").exists()


def test_first_offline_publish_reports_all_files_as_added(tmp_path: Path) -> None:
    """验证没有历史基线时全部文件归入新增并正确写入空发布状态仓库。"""
    source = tmp_path / "build-res"
    _write(source / "ui/login.assetbundle", b"bundle-content")
    cdn_root = tmp_path / "cdn"
    state_root = tmp_path / "state"
    metadata = ReleaseMetadata(
        platform=BuildPlatform.IOS,
        file_list_no=1,
        trigger_mode=ReleaseTriggerMode.MANUAL,
        source_job=None,
        source_build_no=None,
        buildres_commit="c" * 40,
        upload_job="manual-upload",
        upload_build_no=1,
    )
    result = publish_offline(
        OfflinePublishRequest(
            metadata=metadata,
            source_dir=source,
            cdn_root=cdn_root,
            state_root=state_root,
            previous_file_list=None,
        )
    )
    assert result.changes.added == ("ui/login.assetbundle",)
    assert result.changes.changed == ()
    assert result.changes.unchanged == ()
    assert result.changes.removed == ()
    assert (cdn_root / "ios/version_1/ui/login.assetbundle").is_file()


def test_wechat_offline_publish_only_writes_changes_and_reuses_history(tmp_path: Path) -> None:
    """微信使用 wechat 目录和完整清单引用，但新版本只写变化对象。"""
    source = tmp_path / "build-res"
    cdn_root = tmp_path / "cdn"
    state_root = tmp_path / "state"
    _write(source / "config/item.txt", b"v1")
    _write(source / "ui/main", b"same")

    def metadata(version: int) -> ReleaseMetadata:
        return ReleaseMetadata(
            platform=BuildPlatform.WEBGL,
            file_list_no=version,
            trigger_mode=ReleaseTriggerMode.MANUAL,
            source_job=None,
            source_build_no=None,
            buildres_commit="d" * 40,
            upload_job="spacetime_template_WeChat_Res_Upload",
            upload_build_no=version,
        )

    first = publish_offline(
        OfflinePublishRequest(
            metadata=metadata(1),
            source_dir=source,
            cdn_root=cdn_root,
            state_root=state_root,
            previous_file_list=None,
        )
    )
    _write(source / "config/item.txt", b"v2")
    second = publish_offline(
        OfflinePublishRequest(
            metadata=metadata(2),
            source_dir=source,
            cdn_root=cdn_root,
            state_root=state_root,
            previous_file_list=first.snapshot.manifest,
        )
    )

    assert (cdn_root / "wechat/version_2/config/item.txt.zip").is_file()
    assert not (cdn_root / "wechat/version_2/ui/main").exists()
    rows = {row.file_name: row for row in second.snapshot.manifest.rows}
    assert rows["ui/main"].file_version == 1
    assert rows["ui/main"].file_url == "version_1/ui/main"
    assert (state_root / "wechat/server_file_list.txt").read_bytes() == (
        second.snapshot.manifest.to_bytes()
    )
    entry = json.loads((cdn_root / "versions/wechat/entry.json").read_text("utf-8"))
    assert entry["file_list_base_url"] == "/hotupdate/wechat"
