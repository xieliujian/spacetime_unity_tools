"""验证 Android 安装包头内清单与热更运行配置的生成规则。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from resource_hotupdate.package_inputs import (
    create_internal_file_list,
    write_hotupdate_runtime_inputs,
)
from resource_hotupdate.protocol import HotUpdateFileList


def _write(path: Path, data: bytes) -> None:
    """写入测试资源并自动创建父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_internal_file_list_describes_final_package_resources(tmp_path: Path) -> None:
    """包内清单必须只记录最终随包资源，并使用其真实大小和 MD5。"""
    source = tmp_path / "StreamingAssets"
    _write(source / "ui/login.assetbundle", b"bundle-content")
    _write(source / "config/item.txt", b"item-config")
    _write(source / "assetbundledb_ui.txt", b"ui-db")
    _write(source / "ui/login.assetbundle.meta", b"ignored-meta")
    _write(source / "hotupdate.json", b"{\"old\":true}")
    _write(source / "internal_file_list.txt", b"old-list")
    _write(source / ".DS_Store", b"ignored")

    data = create_internal_file_list(source, 7)

    manifest = HotUpdateFileList.parse(data, expected_list_version=7)
    rows = {row.file_name: row for row in manifest.rows}
    assert sorted(rows) == [
        "assetbundledb_ui.txt",
        "config/item.txt",
        "ui/login.assetbundle",
    ]
    bundle = rows["ui/login.assetbundle"]
    assert bundle.file_version == 7
    assert bundle.file_size == 14
    assert bundle.file_md5 == hashlib.md5(b"bundle-content").hexdigest()
    assert bundle.file_url == "version_7/ui/login.assetbundle"
    assert bundle.subpackage_flag == 0


def test_runtime_inputs_write_entry_configuration_and_current_manifest(tmp_path: Path) -> None:
    """打包输入必须写入可配置入口、显式版本和生成后的包内清单。"""
    source = tmp_path / "StreamingAssets"
    _write(source / "ui/login.assetbundle", b"bundle-content")
    entry_url = "http://192.168.5.62:8090/hotupdate/android/entry.json"

    write_hotupdate_runtime_inputs(source, 2, entry_url)

    config = json.loads((source / "hotupdate.json").read_text(encoding="utf-8"))
    assert config == {
        "enabled": True,
        "entryUrl": entry_url,
        "packageVersion": 2,
        "allowEmptyBaselineForDebug": False,
        "enableShaderVariantCollectionWarmup": False,
        "requestTimeoutSeconds": 15,
        "entryProbeTimeoutSeconds": 2,
        "maxExtractedFileBytes": 8 * 1024 * 1024 * 1024,
        "fileRetryCount": 2,
        "retryDelaySeconds": 1.0,
        "maxConcurrentDownloads": 4,
    }
    manifest = HotUpdateFileList.parse(
        (source / "internal_file_list.txt").read_bytes(),
        expected_list_version=2,
    )
    assert [row.file_name for row in manifest.rows] == ["ui/login.assetbundle"]
    manifest_names = {row.file_name for row in manifest.rows}
    assert "hotupdate.json" not in manifest_names
    assert "internal_file_list.txt" not in manifest_names


def test_debug_empty_baseline_keeps_physical_resources_but_writes_zero_rows(
    tmp_path: Path,
) -> None:
    """Debug 空逻辑基线保留包内物理资源，只写出零版本和零字节清单。"""
    source = tmp_path / "StreamingAssets"
    _write(source / "ui/login.assetbundle", b"bundle-content")
    entry_url = "http://192.168.199.180:8090/hotupdate/ios/entry.json"

    write_hotupdate_runtime_inputs(
        source,
        0,
        entry_url,
        allow_empty_baseline_for_debug=True,
    )

    config = json.loads((source / "hotupdate.json").read_text(encoding="utf-8"))
    assert config["packageVersion"] == 0
    assert config["allowEmptyBaselineForDebug"] is True
    assert config["enableShaderVariantCollectionWarmup"] is False
    assert (source / "ui/login.assetbundle").read_bytes() == b"bundle-content"
    assert (source / "internal_file_list.txt").read_bytes() == b""


def test_runtime_inputs_can_explicitly_enable_variant_collection_warmup(
    tmp_path: Path,
) -> None:
    """变体集合预热只有构建输入显式开启时才写入 true。"""
    source = tmp_path / "StreamingAssets"
    _write(source / "ui/login.assetbundle", b"bundle-content")

    write_hotupdate_runtime_inputs(
        source,
        2,
        "https://patch.example.invalid/hotupdate/ios/entry.json",
        enable_shader_variant_collection_warmup=True,
    )

    config = json.loads((source / "hotupdate.json").read_text(encoding="utf-8"))
    assert config["enableShaderVariantCollectionWarmup"] is True


def test_wechat_runtime_inputs_keep_baseline_and_write_empty_manifest(tmp_path: Path) -> None:
    """微信包不内置资源时保留固定基线版本，并写出零字节包内清单触发全量下载。"""
    source = tmp_path / "HotUpdate"
    source.mkdir()
    entry_url = (
        "https://spacetime-game-template-res-cdn-1251962014.cos.ap-shanghai.myqcloud.com/"
        "versions/wechat/entry.json"
    )

    write_hotupdate_runtime_inputs(
        source,
        2,
        entry_url,
        allow_empty_internal_file_list=True,
    )

    config = json.loads((source / "hotupdate.json").read_text(encoding="utf-8"))
    assert config["packageVersion"] == 2
    assert config["entryUrl"] == entry_url
    assert config["allowEmptyBaselineForDebug"] is False
    assert (source / "internal_file_list.txt").read_bytes() == b""


def test_runtime_inputs_write_ordered_local_and_cos_entry_candidates(tmp_path: Path) -> None:
    """运行配置必须保留本地优先、COS 兜底的完整入口顺序。"""
    source = tmp_path / "StreamingAssets"
    _write(source / "ui/login.assetbundle", b"bundle-content")
    home = "http://192.168.199.180:8090/hotupdate/android/entry.json"
    company = "http://192.168.5.62:8090/hotupdate/android/entry.json"
    cos = (
        "https://spacetime-game-template-res-cdn-1251962014.cos.ap-shanghai.myqcloud.com/"
        "versions/android/entry.json"
    )

    write_hotupdate_runtime_inputs(
        source,
        3,
        home,
        fallback_entry_urls=(company, cos),
    )

    config = json.loads((source / "hotupdate.json").read_text(encoding="utf-8"))
    assert config["entryUrl"] == home
    assert config["entryUrls"] == [home, company, cos]


@pytest.mark.parametrize(
    ("package_version", "entry_url"),
    (
        (0, "http://192.168.5.62:8090/hotupdate/android/entry.json"),
        (2, "file:///tmp/entry.json"),
        (2, "http://user:pass@192.168.5.62:8090/hotupdate/android/entry.json"),
        (2, "http://192.168.5.62:8090/hotupdate/android/entry.json?token=secret"),
    ),
)
def test_runtime_inputs_reject_invalid_version_or_entry_url(
    tmp_path: Path,
    package_version: int,
    entry_url: str,
) -> None:
    """非正版本或非法入口地址不得生成可发布的包内配置。"""
    source = tmp_path / "StreamingAssets"
    _write(source / "ui/login.assetbundle", b"bundle-content")

    with pytest.raises(ValueError):
        write_hotupdate_runtime_inputs(source, package_version, entry_url)

    assert not (source / "hotupdate.json").exists()
    assert not (source / "internal_file_list.txt").exists()
