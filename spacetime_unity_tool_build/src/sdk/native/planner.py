"""SDK 模块依赖、冲突和确定性计划。"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json

from sdk.native.model import SdkCatalog, SdkModule


@dataclass(frozen=True, slots=True)
class SdkModulePlan:
    """保存按依赖排序的模块集合和内容寻址计划 ID。"""

    modules: tuple[SdkModule, ...]
    plan_id: str

    def __post_init__(self) -> None:
        """校验计划模块和 plan_id 格式。"""
        if not isinstance(self.modules, tuple) or not self.modules:
            raise ValueError("modules 必须是非空 tuple")
        if not all(isinstance(module, SdkModule) for module in self.modules):
            raise TypeError("modules 的每项必须是 SdkModule")
        if len(self.plan_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.plan_id
        ):
            raise ValueError("plan_id 必须是 64 位小写 SHA-256")


class SdkModulePlanner:
    """生成模块依赖顺序、落地冲突检查和确定性计划。"""

    @staticmethod
    def plan(catalog: SdkCatalog, module_ids: tuple[str, ...] = ()) -> SdkModulePlan:
        """按显式模块和其依赖生成稳定计划。"""
        if not isinstance(catalog, SdkCatalog):
            raise TypeError("catalog 必须是 SdkCatalog")
        selected = catalog.select(module_ids)
        if not selected:
            raise ValueError("没有可规划的 SDK 模块")
        by_id = {module.module_id: module for module in catalog.modules}
        visiting: set[str] = set()
        visited: set[str] = set()
        ordered: list[SdkModule] = []

        def visit(module_id: str) -> None:
            """深度优先访问模块，依赖先于模块本身进入结果。"""
            if module_id in visited:
                return
            if module_id in visiting:
                raise ValueError(f"SDK 模块存在依赖循环: {module_id}")
            module = by_id.get(module_id)
            if module is None:
                raise KeyError(f"未找到 SDK 模块依赖: {module_id}")
            visiting.add(module_id)
            for dependency in module.depends_on:
                visit(dependency)
            visiting.remove(module_id)
            visited.add(module_id)
            ordered.append(module)

        for module in selected:
            visit(module.module_id)

        plan_modules = tuple(ordered)
        _validate_conflicts(plan_modules)
        plan_id = _compute_plan_id(plan_modules)
        return SdkModulePlan(plan_modules, plan_id)


def _validate_conflicts(modules: tuple[SdkModule, ...]) -> None:
    """检查 Unity 落地目录和 AAR 文件名冲突。"""
    destinations: dict[str, str] = {}
    aar_paths: dict[str, str] = {}
    for module in modules:
        destination_key = module.unity_destination.casefold()
        destination_owner = destinations.get(destination_key)
        if destination_owner is not None and destination_owner != module.module_id:
            raise ValueError(
                f"SDK 落地目录冲突: {module.unity_destination} "
                f"({destination_owner} 与 {module.module_id})"
            )
        destinations[destination_key] = module.module_id
        aar_key = f"{destination_key}/{module.aar_name.casefold()}"
        aar_owner = aar_paths.get(aar_key)
        if aar_owner is not None and aar_owner != module.module_id:
            raise ValueError(
                f"SDK AAR 路径冲突: {module.unity_destination}/{module.aar_name}"
            )
        aar_paths[aar_key] = module.module_id


def _compute_plan_id(modules: tuple[SdkModule, ...]) -> str:
    """计算只依赖公开模块字段的 SHA-256 计划 ID。"""
    payload = {
        "modules": [
            {
                "abis": list(module.abis),
                "aar_name": module.aar_name,
                "depends_on": list(module.depends_on),
                "gradle_path": module.gradle_path,
                "kind": module.kind.value,
                "manifest_fragments": list(module.manifest_fragments),
                "module_id": module.module_id,
                "secret_refs": list(module.secret_refs),
                "unity_destination": module.unity_destination,
                "variant": module.variant,
            }
            for module in modules
        ],
        "schema_version": 1,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


__all__ = ["SdkModulePlan", "SdkModulePlanner"]
