"""生成安装包内部清单与资源热更运行配置。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from compatibility.file_list_dto import create_file_list_row

from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.snapshot import _scan_source

_INT32_MAX = 2**31 - 1
_DEFAULT_TIMEOUT_SECONDS = 15
_DEFAULT_ENTRY_PROBE_TIMEOUT_SECONDS = 2
_DEFAULT_MAX_EXTRACTED_BYTES = 8 * 1024 * 1024 * 1024
_DEFAULT_RETRY_COUNT = 2
_DEFAULT_RETRY_DELAY_SECONDS = 1.0
_DEFAULT_CONCURRENT_DOWNLOADS = 4


def _validate_package_version(package_version: int) -> int:
    """校验安装包资源基线为正 Int32。"""
    is_integer = isinstance(package_version, int) and not isinstance(package_version, bool)
    is_valid = is_integer and 1 <= package_version <= _INT32_MAX
    if not is_valid:
        raise ValueError("package_version 必须是正 Int32")
    return package_version


def validate_entry_url(entry_url: str) -> str:
    """校验热更入口为不含凭据、查询和片段的绝对 HTTP(S) 地址。"""
    if not isinstance(entry_url, str):
        raise ValueError("entry_url 必须是字符串")
    trimmed = entry_url.strip()
    if not trimmed or trimmed != entry_url:
        raise ValueError("entry_url 不得为空或包含首尾空白")
    parsed = urlsplit(entry_url)
    is_valid = (
        parsed.scheme in {"http", "https"}
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
    )
    if not is_valid:
        raise ValueError("entry_url 必须是无凭据、无查询、无片段的 HTTP(S) 绝对地址")
    return entry_url


def create_internal_file_list(source_dir: Path, package_version: int) -> bytes:
    """扫描最终包内资源并生成当前基线的 internal_file_list.txt 字节。"""
    version = _validate_package_version(package_version)
    resolved_source = source_dir.resolve()
    if not resolved_source.is_dir():
        raise ValueError(f"包内资源目录不存在: {source_dir}")
    scanned_files = _scan_source(resolved_source)
    rows = []
    for item in scanned_files:
        encoded_path = quote(f"version_{version}/{item.logical_path}", safe="/")
        rows.append(
            create_file_list_row(
                file_name=item.logical_path,
                file_version=version,
                file_size=item.source_path.stat().st_size,
                file_md5=item.file_md5,
                file_url=encoded_path,
                subpackage_flag=0,
            )
        )
    manifest = HotUpdateFileList(file_list_no=version, rows=tuple(rows))
    return manifest.to_bytes()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """通过同目录临时文件原子写入输出文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{uuid4().hex}")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def write_hotupdate_runtime_inputs(
    source_dir: Path,
    package_version: int,
    entry_url: str,
    *,
    fallback_entry_urls: tuple[str, ...] = (),
    allow_empty_baseline_for_debug: bool = False,
    allow_empty_internal_file_list: bool = False,
    enable_shader_variant_collection_warmup: bool = False,
    request_timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
    entry_probe_timeout_seconds: int = _DEFAULT_ENTRY_PROBE_TIMEOUT_SECONDS,
    max_extracted_file_bytes: int = _DEFAULT_MAX_EXTRACTED_BYTES,
    file_retry_count: int = _DEFAULT_RETRY_COUNT,
    retry_delay_seconds: float = _DEFAULT_RETRY_DELAY_SECONDS,
    max_concurrent_downloads: int = _DEFAULT_CONCURRENT_DOWNLOADS,
) -> None:
    """生成安装包头内清单和供 Core 读取的 hotupdate.json。"""
    if allow_empty_baseline_for_debug:
        if package_version != 0:
            raise ValueError("空逻辑基线测试的 package_version 必须为 0")
        version = 0
    else:
        version = _validate_package_version(package_version)
    validated_entry_url = validate_entry_url(entry_url)
    if (
        not isinstance(entry_probe_timeout_seconds, int)
        or isinstance(entry_probe_timeout_seconds, bool)
        or entry_probe_timeout_seconds <= 0
    ):
        raise ValueError("入口探测超时必须是正整数")
    validated_entry_urls = [validated_entry_url]
    for fallback_entry_url in fallback_entry_urls:
        validated_fallback = validate_entry_url(fallback_entry_url)
        if validated_fallback in validated_entry_urls:
            raise ValueError("热更入口候选不得重复")
        validated_entry_urls.append(validated_fallback)
    use_empty_manifest = allow_empty_baseline_for_debug or allow_empty_internal_file_list
    internal_manifest = b"" if use_empty_manifest else create_internal_file_list(source_dir, version)
    config: dict[str, object] = {
        "enabled": True,
        "entryUrl": validated_entry_url,
        "packageVersion": version,
        "allowEmptyBaselineForDebug": allow_empty_baseline_for_debug,
        "enableShaderVariantCollectionWarmup": enable_shader_variant_collection_warmup,
        "requestTimeoutSeconds": request_timeout_seconds,
        "entryProbeTimeoutSeconds": entry_probe_timeout_seconds,
        "maxExtractedFileBytes": max_extracted_file_bytes,
        "fileRetryCount": file_retry_count,
        "retryDelaySeconds": retry_delay_seconds,
        "maxConcurrentDownloads": max_concurrent_downloads,
    }
    if len(validated_entry_urls) > 1:
        config["entryUrls"] = validated_entry_urls
    config_bytes = (
        json.dumps(config, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    _atomic_write_bytes(source_dir / "hotupdate.json", config_bytes)
    _atomic_write_bytes(source_dir / "internal_file_list.txt", internal_manifest)
