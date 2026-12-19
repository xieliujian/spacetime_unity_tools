"""验证资源热更新协议只接受当前完整版本目录清单。"""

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


def test_hotupdate_file_list_round_trips_current_version_rows() -> None:
    """验证当前版本六字段清单可确定性写入并严格解析。"""
    file_list = HotUpdateFileList(file_list_no=7, rows=(_row(),))
    encoded = file_list.to_bytes()
    assert encoded.endswith(b"\n")
    parsed = HotUpdateFileList.parse(encoded, expected_list_version=7)
    assert parsed == file_list
    assert parsed.to_bytes() == encoded


def test_hotupdate_file_list_rejects_nonzero_subpackage_flag() -> None:
    """验证当前不做子包，任意非零 FileSubpackID 都必须拒绝。"""
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(file_list_no=7, rows=(_row(flag=1),))
    data = b"config/item.txt\t7\t10\t" + b"a" * 32 + b"\tversion_7/config/item.txt.zip\t1\n"
    with pytest.raises(CompatibilityError):
        HotUpdateFileList.parse(data, expected_list_version=7)


def test_hotupdate_file_list_rejects_historical_or_foreign_urls() -> None:
    """验证当前快照不得混用历史目录或其他版本目录。"""
    for url in ("version_6/config/item.txt.zip", "other/config/item.txt.zip"):
        with pytest.raises(CompatibilityError):
            HotUpdateFileList(file_list_no=7, rows=(_row(url=url),))


def test_hotupdate_file_list_rejects_url_for_another_logical_file() -> None:
    """验证版本目录内 URL 仍必须与 FileName 对应的原始或 zip 路径一致。"""
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(
            file_list_no=7,
            rows=(_row(url="version_7/config/other.txt.zip"),),
        )


def test_hotupdate_file_list_rejects_wrong_version_and_duplicate_names() -> None:
    """验证解析时文件版本必须统一且文件名不能重复。"""
    row6 = _row(version=6)
    with pytest.raises(CompatibilityError):
        HotUpdateFileList(file_list_no=7, rows=(row6,))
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
