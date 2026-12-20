"""验证资源热更新协议接受指向历史增量目录的完整清单。"""

import pytest

from compatibility.file_list_dto import create_file_list_row
from core.errors import CompatibilityError
from resource_hotupdate.protocol import HotUpdateFileList


def _row(
    name: str = "config/item.txt",
    version: int = 7,
    flag: int = 0,
    url: str | None = None,
):
    """构造测试用六字段协议行。"""
    file_url = f"version_{version}/{name}.zip" if url is None else url
    return create_file_list_row(
        file_name=name,
        file_version=version,
        file_size=10,
        file_md5="a" * 32,
        file_url=file_url,
        subpackage_flag=flag,
    )


def test_hotupdate_file_list_round_trips_mixed_incremental_version_rows() -> None:
    """验证完整清单可同时引用历史对象和当前新增对象。"""
    historical = _row(name="audio/login.bank", version=6, url="version_6/audio/login.bank")
    current = _row()
    file_list = HotUpdateFileList(file_list_no=7, rows=(historical, current))
    encoded = file_list.to_bytes()
    assert encoded.endswith(b"\n")
    parsed = HotUpdateFileList.parse(encoded, expected_list_version=7)
    assert parsed == file_list
    assert parsed.to_bytes() == encoded
    assert [row.file_version for row in parsed.rows] == [6, 7]


def test_hotupdate_file_list_rejects_nonzero_subpackage_flag() -> None:
    """验证当前不做子包，任意非零 FileSubpackID 都必须拒绝。"""
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(file_list_no=7, rows=(_row(flag=1),))
    data = b"config/item.txt\t7\t10\t" + b"a" * 32 + b"\tversion_7/config/item.txt.zip\t1\n"
    with pytest.raises(CompatibilityError):
        HotUpdateFileList.parse(data, expected_list_version=7)


def test_hotupdate_file_list_rejects_foreign_url_directory() -> None:
    """验证对象 URL 只能指向该行 FileVersion 对应的目录。"""
    for url in ("other/config/item.txt.zip",):
        with pytest.raises(CompatibilityError):
            HotUpdateFileList(file_list_no=7, rows=(_row(url=url),))
    mismatched = _row(version=6, url="version_7/config/item.txt.zip")
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(file_list_no=7, rows=(mismatched,))


def test_hotupdate_file_list_rejects_url_for_another_logical_file() -> None:
    """验证版本目录内 URL 仍必须与 FileName 对应的原始或 zip 路径一致。"""
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(
            file_list_no=7,
            rows=(_row(url="version_7/config/other.txt.zip"),),
        )


@pytest.mark.parametrize(
    "name",
    (
        "WritingBin.txt",
        "external_file_list.txt",
        "config/item.hotupdate.install.tmp",
        "ui/FOLDER.HOTUPDATE.INSTALL.TMP/asset.bundle",
    ),
)
def test_hotupdate_file_list_rejects_runtime_reserved_logical_names(name: str) -> None:
    """验证解析或构造清单时拒绝客户端事务保留的逻辑路径。"""
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(file_list_no=7, rows=(_row(name=name),))
    data = f"{name}\t7\t10\t{'a' * 32}\tversion_7/{name}.zip\t0\n".encode()
    with pytest.raises(CompatibilityError):
        HotUpdateFileList.parse(data, expected_list_version=7)


def test_hotupdate_file_list_rejects_future_version_and_duplicate_names() -> None:
    """验证行版本不能超过清单版本且文件名不能重复。"""
    row8 = _row(version=8)
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(file_list_no=7, rows=(row8,))
    data = (
        b"config/item.txt\t7\t10\t"
        + b"a" * 32
        + b"\tversion_7/config/item.txt.zip\t0\n"
        + b"config/item.txt\t7\t10\t"
        + b"a" * 32
        + b"\tversion_7/config/item.txt.zip\t0\n"
    )
    with pytest.raises(CompatibilityError):
        HotUpdateFileList.parse(data, expected_list_version=7)
