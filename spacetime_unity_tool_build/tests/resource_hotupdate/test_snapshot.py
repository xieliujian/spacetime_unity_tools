"""验证 BuildRes 到增量 version_N 对象目录和完整清单的生成规则。"""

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


def test_first_snapshot_creates_version_directory_with_all_objects(tmp_path: Path) -> None:
    """验证首次发布写出全部对象、确定性清单 zip 并排除构建辅助文件。"""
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


@pytest.mark.parametrize(
    "relative_path",
    (
        "WritingBin.txt",
        "WritingBin.txt/ui.assetbundle",
        "config/item.hotupdate.install.tmp",
        "ui/FOO.HOTUPDATE.INSTALL.TMP/asset.bundle",
    ),
)
def test_snapshot_rejects_runtime_reserved_logical_paths(
    tmp_path: Path,
    relative_path: str,
) -> None:
    """验证压缩后的传输后缀不能绕过 BuildRes 逻辑路径保留检查。"""
    source = tmp_path / "source"
    _write(source / relative_path, b"reserved-resource")

    with pytest.raises(ValueError, match="保留名称"):
        create_version_snapshot(
            source_dir=source,
            cdn_root=tmp_path / "cdn",
            platform=BuildPlatform.ANDROID,
            file_list_no=1,
        )

    assert not (tmp_path / "cdn" / "android" / "version_1").exists()


def test_snapshot_second_version_contains_only_changed_and_added_objects(
    tmp_path: Path,
) -> None:
    """验证第二版仅写变化和新增对象，未变化行继续引用第一版。"""
    source = tmp_path / "source"
    cdn_root = tmp_path / "cdn"
    _source_tree(source)
    first = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=1,
    )
    _write(source / "config/item.txt", b"new-item-config")
    _write(source / "audio/new.bank", b"new")
    (source / "assetbundledb_ui.txt").unlink()

    second = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=2,
        previous_file_list=first.manifest,
    )

    second_dir = cdn_root / "android/version_2"
    assert sorted(path.name for path in second_dir.iterdir()) == [
        "audio",
        "config",
        "file_list.txt.zip",
    ]
    assert not (second_dir / "ui/login.assetbundle").exists()
    rows = {row.file_name: row for row in second.manifest.rows}
    assert "assetbundledb_ui.txt" not in rows
    assert rows["config/item.txt"].file_version == 2
    assert rows["config/item.txt"].file_url == "version_2/config/item.txt.zip"
    assert rows["audio/new.bank"].file_version == 2
    assert rows["ui/login.assetbundle"].file_version == 1
    assert rows["ui/login.assetbundle"].file_url == "version_1/ui/login.assetbundle"
    assert (cdn_root / "android/version_1/ui/login.assetbundle").is_file()


def test_snapshot_unchanged_release_reuses_all_object_versions(tmp_path: Path) -> None:
    """验证无内容变化的新版本只写清单，所有对象继续引用历史目录。"""
    source = tmp_path / "source"
    cdn_root = tmp_path / "cdn"
    _source_tree(source)
    first = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=1,
    )

    second = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=2,
        previous_file_list=first.manifest,
    )

    second_dir = cdn_root / "android/version_2"
    assert [path.name for path in second_dir.iterdir()] == ["file_list.txt.zip"]
    assert all(row.file_version == 1 for row in second.manifest.rows)
    assert all(row.file_url.startswith("version_1/") for row in second.manifest.rows)


def test_snapshot_third_version_preserves_multiple_historical_origins(
    tmp_path: Path,
) -> None:
    """验证连续发布时每行保留最后一次变化版本，而不是只回退上一版。"""
    source = tmp_path / "source"
    cdn_root = tmp_path / "cdn"
    _source_tree(source)
    first = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=1,
    )
    _write(source / "config/item.txt", b"v2-item-config")
    second = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=2,
        previous_file_list=first.manifest,
    )
    _write(source / "ui/login.assetbundle", b"v3-bundle-content")

    third = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=3,
        previous_file_list=second.manifest,
    )

    third_dir = cdn_root / "android/version_3"
    assert sorted(path.name for path in third_dir.iterdir()) == [
        "file_list.txt.zip",
        "ui",
    ]
    rows = {row.file_name: row for row in third.manifest.rows}
    assert rows["config/item.txt"].file_version == 2
    assert rows["ui/login.assetbundle"].file_version == 3
    assert rows["audio/UI_01.bank"].file_version == 1


def test_snapshot_rejects_reused_row_with_missing_historical_object(
    tmp_path: Path,
) -> None:
    """验证历史对象缺失时不能生成引用它的新版本清单。"""
    source = tmp_path / "source"
    cdn_root = tmp_path / "cdn"
    _source_tree(source)
    first = create_version_snapshot(
        source_dir=source,
        cdn_root=cdn_root,
        platform=BuildPlatform.ANDROID,
        file_list_no=1,
    )
    (cdn_root / "android/version_1/ui/login.assetbundle").unlink()

    with pytest.raises(ValueError, match="历史对象"):
        create_version_snapshot(
            source_dir=source,
            cdn_root=cdn_root,
            platform=BuildPlatform.ANDROID,
            file_list_no=2,
            previous_file_list=first.manifest,
        )
