"""校验 SDK AAR、ABI 和最终 Unity Manifest。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

from sdk.native.manifest import ANDROID_NS
from sdk.native.model import SdkModule
from sdk.native.planner import SdkModulePlan


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    """描述一个模块级校验问题。"""

    module_id: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """保存按稳定顺序排列的校验问题。"""

    issues: tuple[VerificationIssue, ...]

    @property
    def ok(self) -> bool:
        """没有任何问题时返回 True。"""
        return not self.issues


@dataclass(frozen=True, slots=True)
class SdkVerifyRequest:
    """描述一次 Unity SDK 产物校验请求。"""

    unity_project: Path
    artifact_root: Path
    plan: SdkModulePlan

    def __post_init__(self) -> None:
        """校验目录和计划类型。"""
        if not isinstance(self.unity_project, Path) or not self.unity_project.is_dir():
            raise ValueError("unity_project 必须是已存在的绝对目录")
        if not isinstance(self.artifact_root, Path) or not self.artifact_root.is_dir():
            raise ValueError("artifact_root 必须是已存在的绝对目录")
        if not isinstance(self.plan, SdkModulePlan):
            raise TypeError("plan 必须是 SdkModulePlan")


class SdkVerifier:
    """检查 AAR 结构、ABI 和 Manifest 片段是否完整落地。"""

    def verify(self, request: SdkVerifyRequest) -> VerificationReport:
        """执行全部模块校验并返回汇总报告。"""
        if not isinstance(request, SdkVerifyRequest):
            raise TypeError("request 必须是 SdkVerifyRequest")
        issues: list[VerificationIssue] = []
        for module in request.plan.modules:
            issues.extend(self._verify_module(request, module))
        ordered = tuple(
            sorted(
                issues,
                key=lambda issue: (
                    issue.module_id.encode("utf-8"),
                    issue.code.encode("utf-8"),
                    issue.message.encode("utf-8"),
                ),
            )
        )
        return VerificationReport(ordered)

    def _verify_module(
        self,
        request: SdkVerifyRequest,
        module: SdkModule,
    ) -> list[VerificationIssue]:
        """校验单个模块的 AAR、ABI 和 Manifest。"""
        issues: list[VerificationIssue] = []
        target_dir = request.unity_project / module.unity_destination
        aar_path = target_dir / module.aar_name
        manifest_path = target_dir / "AndroidManifest.xml"
        if not aar_path.is_file():
            issues.append(_issue(module, "aar.missing", f"AAR 不存在: {aar_path}"))
        else:
            issues.extend(_verify_aar(module, aar_path))
        if not manifest_path.is_file():
            issues.append(_issue(module, "manifest.missing", f"Manifest 不存在: {manifest_path}"))
        else:
            issues.extend(self._verify_manifest(request, module, manifest_path))
        return issues

    def _verify_manifest(
        self,
        request: SdkVerifyRequest,
        module: SdkModule,
        manifest_path: Path,
    ) -> list[VerificationIssue]:
        """检查模块声明的 Manifest 节点是否出现在最终 Manifest 中。"""
        issues: list[VerificationIssue] = []
        try:
            root = ET.fromstring(manifest_path.read_bytes())
        except (OSError, ET.ParseError) as exc:
            issues.append(_issue(module, "manifest.invalid", f"Manifest 无法解析: {exc}"))
            return issues
        existing_keys = _element_keys(root)
        for fragment in module.manifest_fragments:
            fragment_path = request.artifact_root / module.module_id / "manifest" / fragment
            if not fragment_path.is_file():
                issues.append(
                    _issue(module, "fragment.missing", f"Manifest 片段不存在: {fragment_path}")
                )
                continue
            for key in _fragment_keys(fragment_path):
                if key not in existing_keys:
                    issues.append(
                        _issue(
                            module,
                            "manifest.element_missing",
                            f"Manifest 缺少节点: {key[0]} android:name={key[1]}",
                        )
                    )
        return issues


def _verify_aar(module: SdkModule, aar_path: Path) -> list[VerificationIssue]:
    """检查 AAR 是否可读、包含 classes 与 Manifest，并覆盖声明 ABI。"""
    issues: list[VerificationIssue] = []
    try:
        with zipfile.ZipFile(aar_path) as archive:
            names = archive.namelist()
    except (OSError, zipfile.BadZipFile) as exc:
        issues.append(_issue(module, "aar.invalid", f"AAR 无法读取: {exc}"))
        return issues
    has_classes = any(
        name == "classes.jar" or (name.startswith("libs/") and name.endswith(".jar"))
        for name in names
    )
    if not has_classes:
        issues.append(_issue(module, "aar.classes_missing", "AAR 缺少 classes.jar"))
    if "AndroidManifest.xml" not in names:
        issues.append(_issue(module, "aar.manifest_missing", "AAR 缺少 AndroidManifest.xml"))
    for abi in module.abis:
        prefix = f"jni/{abi}/"
        if not any(name.startswith(prefix) for name in names):
            issues.append(_issue(module, "aar.abi_missing", f"AAR 缺少 ABI: {abi}"))
    return issues


def _element_keys(root: ET.Element) -> set[tuple[str, str]]:
    """收集 Manifest 中带 android:name 的节点身份。"""
    keys: set[tuple[str, str]] = set()
    for element in root.iter():
        name = element.get(f"{{{ANDROID_NS}}}name")
        if name:
            keys.add((_local_name(element.tag), name))
    return keys


def _fragment_keys(path: Path) -> set[tuple[str, str]]:
    """收集 Manifest 文本片段中带 android:name 的节点身份。"""
    text = path.read_text(encoding="utf-8")
    wrapped = f'<fragments xmlns:android="{ANDROID_NS}">{text}</fragments>'
    try:
        root = ET.fromstring(wrapped)
    except ET.ParseError:
        return set()
    return _element_keys(root)


def _local_name(tag: str) -> str:
    """返回去除命名空间后的标签名。"""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _issue(module: SdkModule, code: str, message: str) -> VerificationIssue:
    """构造模块校验问题。"""
    return VerificationIssue(module.module_id, code, message)


__all__ = [
    "SdkVerifier",
    "SdkVerifyRequest",
    "VerificationIssue",
    "VerificationReport",
]
