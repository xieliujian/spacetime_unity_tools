"""腾讯云 COS SDK 适配器。

领域层只依赖 ``CosObjectGateway``。本模块延迟导入可选的腾讯云 SDK，并把供应商异常
转换为稳定的端口结果；密钥只从环境读取，不写入配置、异常或日志。
"""

from __future__ import annotations

import hashlib
import importlib
import mimetypes
import os
from collections.abc import Mapping
from typing import Any

from ports.cos_storage import CosObjectExistsError, CosObjectHead


class TencentCosGateway:
    """通过腾讯云 ``cos-python-sdk-v5`` 访问单个地域的单个存储桶。"""

    def __init__(self, client: Any, bucket: str) -> None:
        """绑定已经构造的 SDK 客户端和存储桶，不执行网络请求。"""
        if not isinstance(bucket, str) or not bucket.strip():
            raise ValueError("COS 存储桶不能为空")
        if not callable(getattr(client, "put_object", None)):
            raise TypeError("COS 客户端缺少对象操作接口")
        self._client = client
        self._bucket = bucket.strip()

    @classmethod
    def from_environment(cls, bucket: str, region: str) -> "TencentCosGateway":
        """从 ``COS_SECRET_ID``、``COS_SECRET_KEY`` 和可选令牌创建适配器。"""
        if not isinstance(region, str) or not region.strip():
            raise ValueError("COS 地域不能为空")
        secret_id = os.environ.get("COS_SECRET_ID", "").strip()
        secret_key = os.environ.get("COS_SECRET_KEY", "").strip()
        if not secret_id or not secret_key:
            raise RuntimeError("缺少 COS_SECRET_ID 或 COS_SECRET_KEY")
        try:
            sdk: Any = importlib.import_module("qcloud_cos")
        except ModuleNotFoundError as error:
            raise RuntimeError(
                "缺少 cos-python-sdk-v5，请安装工具仓的 cos 可选依赖"
            ) from error
        cos_config_type: Any = getattr(sdk, "CosConfig")
        cos_client_type: Any = getattr(sdk, "CosS3Client")
        config: Any = cos_config_type(
            Region=region.strip(),
            SecretId=secret_id,
            SecretKey=secret_key,
            Token=os.environ.get("COS_SECURITY_TOKEN") or None,
            Scheme="https",
        )
        client: Any = cos_client_type(config)
        return cls(client, bucket)

    def list_keys(self, prefix: str) -> tuple[str, ...]:
        """分页列出前缀下的全部对象键并按字典序返回。"""
        keys: list[str] = []
        marker = ""
        while True:
            response = self._client.list_objects(
                Bucket=self._bucket,
                Prefix=prefix,
                Marker=marker,
                MaxKeys=1000,
            )
            contents = response.get("Contents", ())
            for item in contents:
                key = item.get("Key")
                if isinstance(key, str):
                    keys.append(key)
            truncated = str(response.get("IsTruncated", "false")).casefold() == "true"
            next_marker = response.get("NextMarker", "")
            if not truncated:
                break
            if not isinstance(next_marker, str) or not next_marker or next_marker == marker:
                raise RuntimeError("COS 分页列表缺少可前进的 NextMarker")
            marker = next_marker
        return tuple(sorted(set(keys)))

    def get_bytes(self, key: str) -> bytes | None:
        """读取对象完整字节；404 映射为不存在。"""
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
            body = response["Body"].get_raw_stream().read()
            if not isinstance(body, bytes):
                raise RuntimeError("COS 响应体不是 bytes")
            return body
        except Exception as error:
            if self._is_not_found(error):
                return None
            raise RuntimeError(f"COS 读取对象失败: {key}") from error

    def head(self, key: str) -> CosObjectHead | None:
        """读取对象大小、自定义 SHA256 元数据和 ETag。"""
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=key)
        except Exception as error:
            if self._is_not_found(error):
                return None
            raise RuntimeError(f"COS 读取对象元数据失败: {key}") from error
        headers = self._normalized_headers(response)
        size_text = headers.get("content-length", "")
        sha256 = headers.get("x-cos-meta-sha256", "")
        etag = headers.get("etag", "").strip('"')
        if not size_text.isdigit() or not self._valid_sha256(sha256) or not etag:
            raise RuntimeError(f"COS 对象元数据不完整: {key}")
        return CosObjectHead(key, int(size_text), sha256, etag)

    def put_bytes(
        self,
        key: str,
        content: bytes,
        *,
        sha256: str,
        cache_control: str,
        forbid_overwrite: bool,
    ) -> CosObjectHead:
        """上传内存对象并回读元数据；禁止覆盖冲突映射为端口异常。"""
        if hashlib.sha256(content).hexdigest() != sha256:
            raise ValueError("上传内容 SHA256 与声明不一致")
        request_options: dict[str, object] = {
            "ContentType": mimetypes.guess_type(key)[0] or "application/octet-stream",
            "CacheControl": cache_control,
            "Metadata": {"x-cos-meta-sha256": sha256},
        }
        if forbid_overwrite:
            request_options["ForbidOverwrite"] = "true"
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Body=content,
                Key=key,
                **request_options,
            )
        except Exception as error:
            status = self._status_code(error)
            if status in {409, 412}:
                raise CosObjectExistsError(f"COS 对象已存在且禁止覆盖: {key}") from error
            raise RuntimeError(f"COS 上传对象失败: {key}") from error
        uploaded = self.head(key)
        if uploaded is None:
            raise RuntimeError(f"COS 上传后未找到对象: {key}")
        return uploaded

    def delete(self, key: str) -> None:
        """删除对象；对象已不存在时按幂等成功处理。"""
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except Exception as error:
            if self._is_not_found(error):
                return
            raise RuntimeError(f"COS 回滚删除对象失败: {key}") from error

    @staticmethod
    def _valid_sha256(value: str) -> bool:
        """判断文本是否为小写 64 位十六进制 SHA256。"""
        return len(value) == 64 and all(character in "0123456789abcdef" for character in value)

    @staticmethod
    def _normalized_headers(response: Mapping[str, Any]) -> dict[str, str]:
        """把 SDK 返回头转换为小写键值映射。"""
        return {str(key).casefold(): str(value) for key, value in response.items()}

    @staticmethod
    def _status_code(error: Exception) -> int | None:
        """从 SDK 异常提取 HTTP 状态码，无法识别时返回 ``None``。"""
        getter = getattr(error, "get_status_code", None)
        if callable(getter):
            value = getter()
        else:
            value = getattr(error, "status_code", None)
            if callable(value):
                value = value()
        return value if isinstance(value, int) else None

    @classmethod
    def _is_not_found(cls, error: Exception) -> bool:
        """判断 SDK 异常是否表示对象不存在。"""
        return cls._status_code(error) == 404


__all__ = ["TencentCosGateway"]
