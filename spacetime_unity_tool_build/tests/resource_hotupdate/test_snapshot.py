"""验证 BuildRes 到完整 version_N 快照的离线生成规则。"""

import hashlib
import zipfile
from pathlib import Path

import pytest

from core.platforms import BuildPlatform
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.snapshot import create_version_snapshot


def _write(path: Path, data: bytes) -> None:
    """写入测试输入文件并自动创建父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _source_tree(root: Path) -> None:
    """创建包含压缩对象、普通对象和应排除文件的 BuildRes。"""
    _write(root / "config/item.txt", b"item-config")
    _write(root / "assetbundledb_ui.txt", b"ui-db")
    _write(root / "ui/login.assetbundle", b"bundle-content")
    _write(root / "audio/UI_01.bank", b"bank")
    _write(root / "ui/login.assetbundle.manifest", b"ignored")
    _write(root / "config/item.txt.meta", b"ignored")
    _write(root / ".git/objects/fake", b"ignored")
    _write(root / ".DS_Store", b"ignored")
    _write(root / "appconfig.json", b"ignored")
    _write(root / "README.md", b"ignored")
    _write(root / "internal_file_list.txt", b"ignored")


def test_snapshot_creates_complete_current_version_directory(tmp_path: Path) -> None:
    """验证快照写出完整对象、确定性清单 zip 并排除仓库和构建辅助文件。"""
    source = tmp_path / "source"
    cdn_root = tmp_path / "cdn"
    _source_tree(source)

    result = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=7,
    )

    assert result.relative_version_dir == "android/version_7"
    version_dir = cdn_root / "android" / "version_7"
    assert result.version_dir == version_dir
    assert sorted(path.name for path in version_dir.iterdir()) == [
        "assetbundledb_ui.txt.zip",
        "audio",
        "config",
        "file_list.txt.zip",
        "ui",
    ]
    assert (version_dir / "audio/UI_01.bank").read_bytes() == b"bank"
    assert not (version_dir / "README.md").exists()
    assert not (version_dir / "appconfig.json").exists()
    assert not (version_dir / "internal_file_list.txt").exists()

    with zipfile.ZipFile(version_dir / "config/item.txt.zip") as archive:
        assert archive.namelist() == ["config/item.txt"]
        assert archive.read("config/item.txt") == b"item-config"
    with zipfile.ZipFile(version_dir / "assetbundledb_ui.txt.zip") as archive:
        assert archive.namelist() == ["assetbundledb_ui.txt"]

    with zipfile.ZipFile(version_dir / "file_list.txt.zip") as archive:
        assert archive.namelist() == ["file_list.txt"]
        manifest_bytes = archive.read("file_list.txt")
    manifest = HotUpdateFileList.parse(manifest_bytes, expected_list_version=7)
    assert [row.file_name for row in manifest.rows] == [
        "assetbundledb_ui.txt",
        "audio/UI_01.bank",
        "config/item.txt",
        "ui/login.assetbundle",
    ]
    rows = {row.file_name: row for row in manifest.rows}
    config_row = rows["config/item.txt"]
    assert config_row.file_url == "version_7/config/item.txt.zip"
    assert config_row.file_size == (version_dir / "config/item.txt.zip").stat().st_size
    assert config_row.file_md5 == hashlib.md5(b"item-config").hexdigest()
    assert config_row.subpackage_flag == 0
    raw_row = rows["ui/login.assetbundle"]
    assert raw_row.file_url == "version_7/ui/login.assetbundle"
    assert raw_row.file_size == len(b"bundle-content")
    assert result.manifest == manifest


def test_snapshot_is_deterministic_across_output_roots(tmp_path: Path) -> None:
    """验证相同输入和版本得到完全相同的清单与压缩对象字节。"""
    source = tmp_path / "source"
    _source_tree(source)
    first = create_version_snapshot(
        source_dir=source,
        cdn_root=tmp_path / "cdn-a",
        platform=BuildPlatform.IOS,
        file_list_no=9,
    )
    second = create_version_snapshot(
        source_dir=source,
        cdn_root=tmp_path / "cdn-b",
        platform=BuildPlatform.IOS,
        file_list_no=9,
    )
    for relative in (
        "file_list.txt.zip",
        "config/item.txt.zip",
        "assetbundledb_ui.txt.zip",
    ):
        assert (first.version_dir / relative).read_bytes() == (
            second.version_dir / relative
        ).read_bytes()


def test_snapshot_refuses_to_overwrite_existing_version(tmp_path: Path) -> None:
    """验证已存在的 version_N 目录不会被覆盖。"""
    source = tmp_path / "source"
    _source_tree(source)
    cdn_root = tmp_path / "cdn"
    target = cdn_root / "android" / "version_7"
    target.mkdir(parents=True)
    with pytest.raises(FileExistsError):
        create_version_snapshot(
            source_dir=source,
            cdn_root=cdn_root,
            platform=BuildPlatform.ANDROID,
            file_list_no=7,
        )


def test_snapshot_rejects_transfer_path_collision(tmp_path: Path) -> None:
    """验证压缩依赖库与同名原始 zip 资源发生传输路径碰撞时失败。"""
    source = tmp_path / "source"
    _write(source / "assetbundledb_ui.txt", b"database")
    _write(source / "assetbundledb_ui.txt.zip", b"raw-zip-resource")

    with pytest.raises(ValueError, match="传输路径冲突"):
        create_version_snapshot(
            source_dir=source,
            cdn_root=tmp_path / "cdn",
            platform=BuildPlatform.ANDROID,
            file_list_no=1,
        )
