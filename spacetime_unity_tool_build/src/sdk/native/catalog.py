"""SDK 模块 catalog 的严格 TOML 加载器。"""

from __future__ import annotations

from typing import cast

import tomli

from sdk.native.model import SdkCatalog, SdkModule, SdkModuleKind

_ROOT_KEYS = {"modules"}
_MODULE_KEYS = {
    "module_id",
    "gradle_path",
    "kind",
    "aar_name",
    "unity_destination",
    "depends_on",
    "manifest_fragments",
    "secret_refs",
    "abis",
    "variant",
}
_REQUIRED_KEYS = {
    "module_id",
    "gradle_path",
    "kind",
    "aar_name",
    "unity_destination",
}


class SdkCatalogLoader:
    """从 UTF-8 TOML 字节加载 SDK 模块 catalog。"""

    @staticmethod
    def from_toml(payload: bytes) -> SdkCatalog:
        """解析 catalog；未知字段、坏类型和重复模块立即失败。"""
        if not isinstance(payload, bytes):
            raise TypeError("payload 必须是 bytes")
        try:
            document = tomli.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, tomli.TOMLDecodeError, ValueError) as exc:
            raise ValueError("SDK catalog TOML 无法解析") from exc
        root = _mapping(document, "catalog")
        if set(root) != _ROOT_KEYS:
            raise ValueError("SDK catalog 根字段必须只有 modules")
        raw_modules = root["modules"]
        if not isinstance(raw_modules, list):
            raise ValueError("modules 必须是 array")
        module_items = cast(list[object], raw_modules)
        modules = tuple(_module(_mapping(item, "module")) for item in module_items)
        ordered = tuple(sorted(modules, key=lambda module: module.module_id.encode("utf-8")))
        return SdkCatalog(ordered)


def _module(document: dict[str, object]) -> SdkModule:
    """从严格字段字典构造一个 SdkModule。"""
    keys = set(document)
    if not _REQUIRED_KEYS.issubset(keys) or keys - _MODULE_KEYS:
        raise ValueError("SDK module 字段不符合 schema")
    try:
        kind = SdkModuleKind(_string(document["kind"]))
    except ValueError as exc:
        raise ValueError("SDK module kind 不支持") from exc
    return SdkModule(
        module_id=_string(document["module_id"]),
        gradle_path=_string(document["gradle_path"]),
        kind=kind,
        aar_name=_string(document["aar_name"]),
        unity_destination=_string(document["unity_destination"]),
        depends_on=_string_tuple(document.get("depends_on", []), "depends_on"),
        manifest_fragments=_string_tuple(
            document.get("manifest_fragments", []), "manifest_fragments"
        ),
        secret_refs=_string_tuple(document.get("secret_refs", []), "secret_refs"),
        abis=_string_tuple(document.get("abis", []), "abis"),
        variant=_string(document.get("variant", "release")),
    )


def _mapping(value: object, field_name: str) -> dict[str, object]:
    """读取 TOML table，并拒绝非字符串键。"""
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} 必须是 table")
    raw = cast(dict[object, object], value)
    if not all(isinstance(key, str) for key in raw):
        raise ValueError(f"{field_name} key 必须是 str")
    return cast(dict[str, object], raw)


def _string(value: object) -> str:
    """读取非空字符串。"""
    if not isinstance(value, str) or not value:
        raise ValueError("SDK 字段必须是非空字符串")
    return value


def _string_tuple(value: object, field_name: str) -> tuple[str, ...]:
    """读取字符串 array 并转换为 tuple。"""
    if not isinstance(value, list):
        raise ValueError(f"{field_name} 必须是 array")
    items = cast(list[object], value)
    return tuple(_string(item) for item in items)


__all__ = ["SdkCatalogLoader"]
