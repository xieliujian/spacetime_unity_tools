"""资源热更新六字段文件列表的当前协议封装。

复用 ``compatibility`` 的严格解析、Writer 和 DTO，在其上增加当前热更范围的约束：
所有行版本必须等于当前 FileListNo，所有 URL 位于当前 ``version_N`` 目录，
``FileSubpackID`` 必须固定为 ``0``。
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from compatibility.file_list_dto import FileListRow, create_file_list_row
from compatibility.file_list_parser import LegacyFileListParser
from compatibility.file_list_writer import LegacyFileListWriter
from compatibility.line_endings import LineEnding
from core.errors import CompatibilityError

from resource_hotupdate.layout import version_directory_name

_INT32_MAX = 2**31 - 1


def _validate_file_list_no(value: object) -> int:
    """校验 FileListNo 为正 Int32。

    参数：
        value: 待校验版本值。

    返回：
        合法版本号。

    异常：
        类型或范围非法时抛出 ``CompatibilityError``。

    约束与副作用：
        纯函数。
    """
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value <= 0
        or value > _INT32_MAX
    ):
        raise CompatibilityError("file_list_no 必须是正 Int32")
    return value


def _validate_current_url(file_list_no: int, file_name: str, file_url: str) -> None:
    """校验对象 URL 对应当前版本和逻辑文件路径。

    参数：
        file_list_no: 当前列表版本。
        file_name: 已通过通用协议校验的逻辑文件名。
        file_url: 待校验的相对 URL。

    返回：
        无。

    异常：
        不是当前文件原始路径或 zip 路径时抛出 ``CompatibilityError``。

    约束与副作用：
        纯内存校验，不访问网络。
    """
    directory_name = version_directory_name(file_list_no)
    raw_url = quote(f"{directory_name}/{file_name}", safe="/")
    allowed_urls = (raw_url, raw_url + ".zip")
    if file_url not in allowed_urls:
        raise CompatibilityError(
            f"file_url 与当前 FileName 不匹配: expected {allowed_urls!r}, got {file_url!r}"
        )


@dataclass(frozen=True, slots=True)
class HotUpdateFileList:
    """资源热更新当前版本的完整六字段文件列表。

    参数：
        file_list_no: 当前正 Int32 版本号。
        rows: 当前版本全部协议行，构造时按文件名 UTF-8 字节序规范化。

    返回：
        无；实例由构造或 ``parse`` 返回。

    异常：
        版本、行类型、子包字段、URL 或文件版本非法时抛出 ``CompatibilityError``。

    约束与副作用：
        不读写文件。所有行必须来自同一当前版本目录且不分包。
    """

    file_list_no: int
    rows: tuple[FileListRow, ...]

    def __post_init__(self) -> None:
        """校验并规范化当前协议的全部行。"""
        version = _validate_file_list_no(self.file_list_no)
        if not isinstance(self.rows, tuple):
            raise CompatibilityError("rows 必须是 tuple")
        seen: set[str] = set()
        for row in self.rows:
            if not isinstance(row, FileListRow):
                raise CompatibilityError("rows 的每一项必须是 FileListRow")
            if row.file_name in seen:
                raise CompatibilityError(f"file_name 重复: {row.file_name!r}")
            seen.add(row.file_name)
            if row.file_version != version:
                raise CompatibilityError("每一行的 file_version 必须等于 file_list_no")
            if row.subpackage_flag != 0:
                raise CompatibilityError("当前资源热更不支持子包，FileSubpackID 必须为 0")
            _validate_current_url(version, row.file_name, row.file_url)
        ordered = tuple(
            sorted(self.rows, key=lambda item: item.file_name.encode("utf-8"))
        )
        object.__setattr__(self, "rows", ordered)

    @classmethod
    def parse(
        cls,
        data: bytes,
        *,
        expected_list_version: int,
    ) -> "HotUpdateFileList":
        """严格解析当前版本完整清单。

        参数：
            data: UTF-8 LF 六字段清单 bytes。
            expected_list_version: 入口指定的当前 FileListNo。

        返回：
            校验并规范化后的 ``HotUpdateFileList``。

        异常：
            通用协议解析错误或当前热更约束错误时抛出 ``CompatibilityError``。

        约束与副作用：
            复用兼容 Parser，纯内存执行。
        """
        version = _validate_file_list_no(expected_list_version)
        parsed_rows = LegacyFileListParser(LineEnding.LF).parse(
            data,
            expected_list_version=version,
        )
        rows = tuple(
            create_file_list_row(
                file_name=row.file_name,
                file_version=row.file_version,
                file_size=row.file_size,
                file_md5=row.file_md5,
                file_url=row.file_url,
                subpackage_flag=row.subpackage_flag,
            )
            for row in parsed_rows
        )
        file_list = cls(file_list_no=version, rows=rows)
        return file_list

    def to_bytes(self) -> bytes:
        """生成确定性 UTF-8 LF 六字段清单。

        参数：
            无。

        返回：
            按 UTF-8 文件名排序并以 LF 结束的清单 bytes。

        异常：
            兼容 Writer 校验失败时抛出 ``CompatibilityError``。

        约束与副作用：
            委托兼容 Writer，不执行文件或网络操作。
        """
        encoded = LegacyFileListWriter(LineEnding.LF).write(self.rows)
        return encoded
