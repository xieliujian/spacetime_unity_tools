"""腾讯云 COS 发布端所需的对象存储端口。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class CosObjectExistsError(RuntimeError):
    """表示禁止覆盖的不变对象已经存在。"""


@dataclass(frozen=True, slots=True)
class CosObjectHead:
    """远端对象的大小、SHA256 和用于并发检查的实体标识。"""

    key: str
    size: int
    sha256: str
    etag: str


class CosObjectGateway(Protocol):
    """隔离腾讯云 SDK 与资源热更领域编排的最小协议。"""

    def list_keys(self, prefix: str) -> tuple[str, ...]:
        """列出指定前缀下的全部对象键。"""
        ...

    def get_bytes(self, key: str) -> bytes | None:
        """读取对象；对象不存在时返回 ``None``。"""
        ...

    def head(self, key: str) -> CosObjectHead | None:
        """读取对象元数据；对象不存在时返回 ``None``。"""
        ...

    def put_bytes(
        self,
        key: str,
        content: bytes,
        *,
        sha256: str,
        cache_control: str,
        forbid_overwrite: bool,
    ) -> CosObjectHead:
        """上传对象并返回服务端确认的元数据。"""
        ...

    def delete(self, key: str) -> None:
        """删除一个本次失败尝试刚创建的对象。"""
        ...


__all__ = ["CosObjectExistsError", "CosObjectGateway", "CosObjectHead"]
