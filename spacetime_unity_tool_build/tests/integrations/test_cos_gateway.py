"""验证腾讯云 COS SDK 适配器的参数映射与凭据检查。"""

from __future__ import annotations

import hashlib

import pytest

from integrations.cos import TencentCosGateway


class _FakeSdkClient:
    """记录 put_object 关键字并返回可回读对象头的 SDK 替身。"""

    def __init__(self) -> None:
        self.put_kwargs: dict[str, object] = {}

    def put_object(self, **kwargs: object) -> dict[str, object]:
        """保存上传调用参数，模拟 SDK 成功返回。"""
        self.put_kwargs = dict(kwargs)
        return {"ETag": '"etag"'}

    def head_object(self, **kwargs: object) -> dict[str, str]:
        """返回 put_bytes 回读所需的长度、摘要和实体标识。"""
        assert kwargs["Key"] == "android/version_1/test.txt"
        body = self.put_kwargs["Body"]
        content = body if isinstance(body, bytes) else b""
        return {
            "Content-Length": str(len(content)),
            "x-cos-meta-sha256": hashlib.sha256(content).hexdigest(),
            "ETag": "etag",
        }


class _MissingObjectError(Exception):
    """模拟腾讯云 SDK 通过 get_status_code 暴露 404 的服务异常。"""

    def get_status_code(self) -> int:
        """返回服务端 HTTP 状态码。"""
        return 404


def test_put_bytes_maps_sdk_supported_headers_and_metadata() -> None:
    """SDK 参数必须使用命名映射，不能传入未支持的 Headers 参数。"""
    client = _FakeSdkClient()
    gateway = TencentCosGateway(client, "bucket-1250000000")
    content = b"probe"

    result = gateway.put_bytes(
        "android/version_1/test.txt",
        content,
        sha256=hashlib.sha256(content).hexdigest(),
        cache_control="public, max-age=60",
        forbid_overwrite=True,
    )

    assert result.size == len(content)
    assert client.put_kwargs["ContentType"] == "text/plain"
    assert client.put_kwargs["CacheControl"] == "public, max-age=60"
    assert client.put_kwargs["Metadata"] == {
        "x-cos-meta-sha256": hashlib.sha256(content).hexdigest()
    }
    assert client.put_kwargs["ForbidOverwrite"] == "true"
    assert "Headers" not in client.put_kwargs


def test_from_environment_rejects_missing_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺少任一密钥环境变量时必须在创建 SDK 客户端前失败。"""
    monkeypatch.delenv("COS_SECRET_ID", raising=False)
    monkeypatch.delenv("COS_SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError, match="COS_SECRET_ID"):
        TencentCosGateway.from_environment("bucket-1250000000", "ap-shanghai")


def test_missing_objects_map_sdk_404_to_none() -> None:
    """SDK 的 get_status_code 返回 404 时读取和对象头查询都应映射为不存在。"""

    class _MissingClient:
        def put_object(self, **_kwargs: object) -> object:
            """满足构造器的最小操作接口检查，本测试不调用上传。"""
            raise AssertionError("不应调用上传")

        def get_object(self, **_kwargs: object) -> object:
            """模拟读取不存在对象。"""
            raise _MissingObjectError()

        def head_object(self, **_kwargs: object) -> object:
            """模拟查询不存在对象头。"""
            raise _MissingObjectError()

    gateway = TencentCosGateway(_MissingClient(), "bucket-1250000000")

    assert gateway.get_bytes("versions/android/entry.json") is None
    assert gateway.head("versions/android/entry.json") is None
