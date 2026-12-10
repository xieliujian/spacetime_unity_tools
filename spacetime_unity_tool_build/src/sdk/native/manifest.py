"""把 SDK Manifest 文本片段结构化合并到 Unity AndroidManifest。"""

from __future__ import annotations

import copy
import xml.etree.ElementTree as ET

ANDROID_NS = "http://schemas.android.com/apk/res/android"
ET.register_namespace("android", ANDROID_NS)

_ROOT_TAGS = frozenset({"uses-permission", "permission"})
_APPLICATION_TAGS = frozenset(
    {
        "activity",
        "activity-alias",
        "meta-data",
        "provider",
        "receiver",
        "service",
        "uses-library",
    }
)


class ManifestMergeError(ValueError):
    """表示 Manifest 片段无法解析或同一节点出现冲突。"""


class UnityManifestMerger:
    """按节点身份合并权限、Activity 和 application 子节点。"""

    @staticmethod
    def merge(existing: bytes | None, fragments: tuple[bytes, ...]) -> bytes:
        """合并 Manifest 并返回确定性 UTF-8 XML。"""
        if existing is not None and not isinstance(existing, bytes):
            raise TypeError("existing 必须是 bytes 或 None")
        if not isinstance(fragments, tuple) or not all(
            isinstance(fragment, bytes) for fragment in fragments
        ):
            raise TypeError("fragments 必须是 bytes tuple")
        if existing is None:
            root = ET.Element("manifest")
        else:
            try:
                root = ET.fromstring(existing)
            except ET.ParseError as exc:
                raise ManifestMergeError("现有 AndroidManifest 无法解析") from exc
        if _local_name(root.tag) != "manifest":
            raise ManifestMergeError("现有 AndroidManifest 根节点不是 manifest")
        application = root.find("application")
        if application is None:
            application = ET.SubElement(root, "application")
        for fragment in fragments:
            UnityManifestMerger._merge_fragment(root, application, fragment)
        ET.indent(root, space="  ")
        merged = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        return merged

    @staticmethod
    def _merge_fragment(
        root: ET.Element,
        application: ET.Element,
        fragment: bytes,
    ) -> None:
        """解析一个文本片段并合并其顶层节点。"""
        try:
            text = fragment.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ManifestMergeError("Manifest 片段不是 UTF-8") from exc
        wrapped = f'<fragments xmlns:android="{ANDROID_NS}">{text}</fragments>'
        try:
            fragment_root = ET.fromstring(wrapped)
        except ET.ParseError as exc:
            raise ManifestMergeError("Manifest 片段 XML 无法解析") from exc
        for element in list(fragment_root):
            tag = _local_name(element.tag)
            if tag in _ROOT_TAGS:
                _merge_element(root, element)
            elif tag == "application":
                for child in list(element):
                    _merge_element(application, child)
            elif tag in _APPLICATION_TAGS:
                _merge_element(application, element)
            else:
                raise ManifestMergeError(f"Manifest 片段不支持顶层节点: {tag}")


def _merge_element(parent: ET.Element, incoming: ET.Element) -> None:
    """按 tag 与 android:name 合并单个节点。"""
    name = incoming.get(f"{{{ANDROID_NS}}}name")
    if not name:
        parent.append(copy.deepcopy(incoming))
        return
    tag = _local_name(incoming.tag)
    for existing in list(parent):
        existing_tag = _local_name(existing.tag)
        existing_name = existing.get(f"{{{ANDROID_NS}}}name")
        if existing_tag != tag or existing_name != name:
            continue
        existing_bytes = _canonical_bytes(existing)
        incoming_bytes = _canonical_bytes(incoming)
        if existing_bytes != incoming_bytes:
            raise ManifestMergeError(f"Manifest 节点冲突: {tag} android:name={name}")
        return
    parent.append(copy.deepcopy(incoming))


def _canonical_bytes(element: ET.Element) -> bytes:
    """复制节点并去除空白后序列化，用于幂等比较。"""
    clone = copy.deepcopy(element)
    _strip_whitespace(clone)
    return ET.tostring(clone, encoding="utf-8")


def _strip_whitespace(element: ET.Element) -> None:
    """递归清除仅由空白组成的 text 与 tail。"""
    if element.text is not None and not element.text.strip():
        element.text = None
    if element.tail is not None and not element.tail.strip():
        element.tail = None
    for child in list(element):
        _strip_whitespace(child)


def _local_name(tag: object) -> str:
    """返回去除 XML 命名空间后的标签名。"""
    if not isinstance(tag, str):
        raise ManifestMergeError("Manifest 节点 tag 不是字符串")
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


__all__ = ["ANDROID_NS", "ManifestMergeError", "UnityManifestMerger"]
