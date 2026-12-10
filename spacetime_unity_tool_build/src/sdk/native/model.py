"""SDK 模块的不可变数据模型。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
import re

_MODULE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]*$")
_GRADLE_PATH_PATTERN = re.compile(r"^(:[A-Za-z0-9_.-]+)+$")
_DESTINATION_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")
_SECRET_REF_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
_ALLOWED_ABIS = frozenset({"arm64-v8a", "armeabi-v7a", "x86", "x86_64"})
_ALLOWED_VARIANTS = frozenset({"debug", "release"})


class SdkModuleKind(Enum):
    """SDK 模块的业务分类，只用于校验和展示，不改变构建流程。"""

    BASE = "base"
    PAYMENT = "payment"
    ADS = "ads"
    PUSH = "push"
    ANALYTICS = "analytics"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class SdkModule:
    """描述一个可独立构建并落地到 Unity 工程的 Android SDK 模块。"""

    module_id: str
    gradle_path: str
    kind: SdkModuleKind
    aar_name: str
    unity_destination: str
    depends_on: tuple[str, ...] = ()
    manifest_fragments: tuple[str, ...] = ()
    secret_refs: tuple[str, ...] = ()
    abis: tuple[str, ...] = ()
    variant: str = "release"

    def __post_init__(self) -> None:
        """校验模块字段、依赖和资源声明。"""
        if not isinstance(self.module_id, str) or _MODULE_ID_PATTERN.fullmatch(self.module_id) is None:
            raise ValueError(f"module_id 非法: {self.module_id!r}")
        if not isinstance(self.gradle_path, str) or _GRADLE_PATH_PATTERN.fullmatch(self.gradle_path) is None:
            raise ValueError(f"gradle_path 非法: {self.gradle_path!r}")
        if not isinstance(self.kind, SdkModuleKind):
            raise TypeError("kind 必须是 SdkModuleKind")
        if not isinstance(self.aar_name, str) or not self.aar_name.endswith(".aar"):
            raise ValueError(f"aar_name 必须是 .aar 文件: {self.aar_name!r}")
        if PurePosixPath(self.aar_name).name != self.aar_name:
            raise ValueError(f"aar_name 不得包含目录: {self.aar_name!r}")
        if (
            not isinstance(self.unity_destination, str)
            or _DESTINATION_PATTERN.fullmatch(self.unity_destination) is None
        ):
            raise ValueError(f"unity_destination 非法: {self.unity_destination!r}")
        if not isinstance(self.variant, str) or self.variant not in _ALLOWED_VARIANTS:
            raise ValueError(f"variant 不支持: {self.variant!r}")
        _validate_string_tuple(self.depends_on, "depends_on")
        _validate_string_tuple(self.manifest_fragments, "manifest_fragments")
        _validate_string_tuple(self.secret_refs, "secret_refs")
        _validate_string_tuple(self.abis, "abis")
        if self.module_id in self.depends_on:
            raise ValueError("depends_on 不得包含自身")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError("depends_on 不得重复")
        for fragment in self.manifest_fragments:
            if PurePosixPath(fragment).name != fragment or not fragment.endswith(".txt"):
                raise ValueError(f"Manifest 片段必须是 .txt 文件名: {fragment!r}")
        for secret_ref in self.secret_refs:
            if _SECRET_REF_PATTERN.fullmatch(secret_ref) is None:
                raise ValueError(f"secret_ref 非法: {secret_ref!r}")
        unknown_abis = set(self.abis) - _ALLOWED_ABIS
        if unknown_abis:
            raise ValueError(f"abis 不支持: {sorted(unknown_abis)}")
        if len(set(self.abis)) != len(self.abis):
            raise ValueError("abis 不得重复")

    @property
    def gradle_project_dir(self) -> str:
        """返回 Gradle 模块相对 Android 根目录的路径。"""
        relative = self.gradle_path.lstrip(":").replace(":", "/")
        return relative

    @property
    def assemble_task(self) -> str:
        """返回当前 variant 对应的固定 Gradle 任务名。"""
        task_name = f"assemble{self.variant.capitalize()}"
        full_task = f"{self.gradle_path}:{task_name}"
        return full_task


@dataclass(frozen=True, slots=True)
class SdkCatalog:
    """保存按 module_id 排序且不重复的 SDK 模块集合。"""

    modules: tuple[SdkModule, ...]

    def __post_init__(self) -> None:
        """校验模块类型、排序和 module_id 唯一性。"""
        if not isinstance(self.modules, tuple) or not all(
            isinstance(module, SdkModule) for module in self.modules
        ):
            raise TypeError("modules 必须是 tuple[SdkModule, ...]")
        ordered = tuple(sorted(self.modules, key=lambda module: module.module_id.encode("utf-8")))
        if ordered != self.modules:
            raise ValueError("modules 必须按 module_id 排序")
        identifiers = [module.module_id.casefold() for module in self.modules]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("module_id 不得重复")

    def find(self, module_id: str) -> SdkModule:
        """按 module_id 精确查找模块。"""
        for module in self.modules:
            if module.module_id == module_id:
                return module
        raise KeyError(f"未找到 SDK 模块: {module_id}")

    def select(self, module_ids: tuple[str, ...]) -> tuple[SdkModule, ...]:
        """按显式 ID 选择模块；空集合表示选择全部模块。"""
        if not isinstance(module_ids, tuple) or not all(
            isinstance(module_id, str) and module_id for module_id in module_ids
        ):
            raise TypeError("module_ids 必须是非空字符串 tuple")
        if len(set(module_ids)) != len(module_ids):
            raise ValueError("module_ids 不得重复")
        if not module_ids:
            return self.modules
        selected = tuple(module for module in self.modules if module.module_id in module_ids)
        selected_ids = {module.module_id for module in selected}
        missing = [module_id for module_id in module_ids if module_id not in selected_ids]
        if missing:
            raise KeyError(f"未找到 SDK 模块: {', '.join(missing)}")
        return selected


def _validate_string_tuple(values: tuple[str, ...], field_name: str) -> None:
    """校验字符串元组字段。"""
    if not isinstance(values, tuple) or not all(isinstance(value, str) and value for value in values):
        raise TypeError(f"{field_name} 必须是非空字符串 tuple")


__all__ = ["SdkCatalog", "SdkModule", "SdkModuleKind"]
