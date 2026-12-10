"""spacetime-sdk 命令行入口。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from sdk.native.catalog import SdkCatalogLoader
from sdk.native.gradle import GradleBuildError, GradleBuildRequest, GradleModuleBuilder
from sdk.native.inject import GradleInjectionRequest, UnityGradleSdkInjector
from sdk.native.model import SdkCatalog
from sdk.native.planner import SdkModulePlan, SdkModulePlanner
from sdk.native.stage import StageRequest, UnitySdkStager
from sdk.native.verify import SdkVerifier, SdkVerifyRequest


def main(argv: Sequence[str] | None = None) -> int:
    """解析命令行并执行对应 SDK 操作。"""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        command = _required(args, "command")
        if command == "validate":
            return _run_validate(args)
        if command == "plan":
            return _run_plan(args)
        if command == "build":
            return _run_build(args)
        if command == "stage":
            return _run_stage(args)
        if command == "inject":
            return _run_inject(args)
        if command == "verify":
            return _run_verify(args)
        raise ValueError(f"未知命令: {command}")
    except (GradleBuildError, OSError, TypeError, ValueError, KeyError) as exc:
        print(f"错误: {exc}")
        return 1


def _build_parser() -> argparse.ArgumentParser:
    """构造 SDK 工具命令树。"""
    parser = argparse.ArgumentParser(prog="spacetime-sdk", description="Unity 原生 SDK 模块工具")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate", help="校验 catalog 和模块依赖")
    _add_catalog_argument(validate)
    _add_json_argument(validate)
    plan = subparsers.add_parser("plan", help="输出确定性模块计划")
    _add_catalog_argument(plan)
    _add_modules_argument(plan)
    _add_json_argument(plan)
    build = subparsers.add_parser("build", help="构建模块并收集 AAR")
    _add_catalog_argument(build)
    _add_modules_argument(build)
    build.add_argument("--android-root", required=True, help="Gradle Android 根目录")
    build.add_argument("--gradle", required=True, help="Gradle 可执行文件")
    build.add_argument("--output", required=True, help="AAR 隔离输出目录")
    _add_json_argument(build)
    stage = subparsers.add_parser("stage", help="把 AAR 和 Manifest 落地到 Unity")
    _add_catalog_argument(stage)
    _add_modules_argument(stage)
    stage.add_argument("--artifacts", required=True, help="build 产出的隔离目录")
    stage.add_argument("--unity-project", required=True, help="Unity 工程根目录")
    _add_json_argument(stage)
    inject = subparsers.add_parser("inject", help="把渠道 AAR 注入导出的 Gradle 工程")
    inject.add_argument("--gradle-project", required=True, help="Unity 导出的 Gradle 工程根目录")
    inject.add_argument("--androidproj", required=True, help="SDK/<渠道>/AndroidProj 目录")
    _add_json_argument(inject)
    verify = subparsers.add_parser("verify", help="校验 AAR、ABI 和最终 Manifest")
    _add_catalog_argument(verify)
    _add_modules_argument(verify)
    verify.add_argument("--artifacts", required=True, help="build 产出的隔离目录")
    verify.add_argument("--unity-project", required=True, help="Unity 工程根目录")
    _add_json_argument(verify)
    return parser


def _add_catalog_argument(parser: argparse.ArgumentParser) -> None:
    """添加 catalog 参数。"""
    parser.add_argument("--catalog", required=True, help="SDK 模块 catalog TOML")


def _add_modules_argument(parser: argparse.ArgumentParser) -> None:
    """添加逗号分隔模块参数。"""
    parser.add_argument("--modules", default="", help="逗号分隔 module_id；省略表示全部")


def _add_json_argument(parser: argparse.ArgumentParser) -> None:
    """添加 JSON 输出开关。"""
    parser.add_argument("--json", action="store_true", help="输出 JSON")


def _run_validate(args: argparse.Namespace) -> int:
    """执行 catalog 和依赖校验。"""
    catalog = _load_catalog(args)
    plan = SdkModulePlanner.plan(catalog)
    output = {
        "module_count": len(catalog.modules),
        "plan_id": plan.plan_id,
    }
    _print_result(args, output, f"OK modules={len(catalog.modules)} plan={plan.plan_id}")
    return 0


def _run_plan(args: argparse.Namespace) -> int:
    """输出模块计划。"""
    catalog = _load_catalog(args)
    plan = SdkModulePlanner.plan(catalog, _module_ids(args))
    output = _plan_dict(plan)
    lines = [f"plan {plan.plan_id}"]
    lines.extend(f"  {module.module_id} -> {module.unity_destination}" for module in plan.modules)
    _print_result(args, output, "\n".join(lines))
    return 0


def _run_build(args: argparse.Namespace) -> int:
    """构建选中模块并输出 AAR 摘要。"""
    catalog = _load_catalog(args)
    plan = SdkModulePlanner.plan(catalog, _module_ids(args))
    android_root = _path(args, "android_root")
    gradle = _path(args, "gradle")
    output_root = _path(args, "output")
    builder = GradleModuleBuilder()
    results: list[dict[str, str]] = []
    for module in plan.modules:
        request = GradleBuildRequest(gradle, android_root, output_root, module)
        result = builder.build(request)
        results.append(
            {
                "module_id": result.module_id,
                "aar": str(result.aar_path),
                "sha256": result.aar_sha256,
                "stdout": str(result.stdout_path),
                "stderr": str(result.stderr_path),
            }
        )
    output: dict[str, object] = {"plan_id": plan.plan_id, "results": results}
    lines = [f"built {len(results)} module(s) plan={plan.plan_id}"]
    lines.extend(f"  {item['module_id']} {item['sha256']}" for item in results)
    _print_result(args, output, "\n".join(lines))
    return 0


def _run_stage(args: argparse.Namespace) -> int:
    """把构建产物落地到 Unity 工程。"""
    catalog = _load_catalog(args)
    plan = SdkModulePlanner.plan(catalog, _module_ids(args))
    request = StageRequest(
        _path(args, "unity_project"),
        _path(args, "artifacts"),
        plan.modules,
    )
    result = UnitySdkStager().stage(request)
    output = {
        "plan_id": plan.plan_id,
        "changed": [str(path) for path in result.changed_paths],
        "manifests": [str(path) for path in result.manifest_paths],
    }
    lines = [f"staged {len(result.changed_paths)} file(s) plan={plan.plan_id}"]
    lines.extend(f"  {path}" for path in result.changed_paths)
    _print_result(args, output, "\n".join(lines))
    return 0


def _run_inject(args: argparse.Namespace) -> int:
    """把渠道 AAR 和 Manifest 注入 Unity 导出的 Gradle 工程。"""
    request = GradleInjectionRequest(
        _path(args, "gradle_project"),
        _path(args, "androidproj"),
    )
    result = UnityGradleSdkInjector().inject(request)
    output = {
        "copied_aars": [str(path) for path in result.copied_aars],
        "build_gradle": str(result.build_gradle_path),
        "manifest": str(result.manifest_path),
        "changed": result.changed,
    }
    lines = [f"injected {len(result.copied_aars)} aar(s) changed={result.changed}"]
    lines.extend(f"  {path}" for path in result.copied_aars)
    _print_result(args, output, "\n".join(lines))
    return 0


def _run_verify(args: argparse.Namespace) -> int:
    """校验落地结果。"""
    catalog = _load_catalog(args)
    plan = SdkModulePlanner.plan(catalog, _module_ids(args))
    request = SdkVerifyRequest(
        _path(args, "unity_project"),
        _path(args, "artifacts"),
        plan,
    )
    report = SdkVerifier().verify(request)
    output = {
        "plan_id": plan.plan_id,
        "ok": report.ok,
        "issues": [
            {"module_id": issue.module_id, "code": issue.code, "message": issue.message}
            for issue in report.issues
        ],
    }
    if report.ok:
        _print_result(args, output, f"verify OK plan={plan.plan_id}")
        return 0
    lines = [f"verify failed: {len(report.issues)} issue(s)"]
    lines.extend(f"  {issue.module_id} {issue.code} {issue.message}" for issue in report.issues)
    _print_result(args, output, "\n".join(lines))
    return 2


def _load_catalog(args: argparse.Namespace) -> SdkCatalog:
    """读取 catalog 文件并解析。"""
    path = _path(args, "catalog")
    payload = path.read_bytes()
    return SdkCatalogLoader.from_toml(payload)


def _module_ids(args: argparse.Namespace) -> tuple[str, ...]:
    """解析逗号分隔的 module_id。"""
    raw = getattr(args, "modules", "")
    if not isinstance(raw, str):
        raise TypeError("modules 必须是字符串")
    if not raw.strip():
        return ()
    module_ids = tuple(item.strip() for item in raw.split(",") if item.strip())
    if not module_ids:
        raise ValueError("modules 不得为空")
    return module_ids


def _plan_dict(plan: SdkModulePlan) -> dict[str, object]:
    """把计划转换为可 JSON 序列化的字典。"""
    return {
        "plan_id": plan.plan_id,
        "modules": [
            {
                "module_id": module.module_id,
                "gradle_path": module.gradle_path,
                "kind": module.kind.value,
                "aar_name": module.aar_name,
                "unity_destination": module.unity_destination,
                "depends_on": list(module.depends_on),
                "manifest_fragments": list(module.manifest_fragments),
                "secret_refs": list(module.secret_refs),
                "abis": list(module.abis),
                "variant": module.variant,
            }
            for module in plan.modules
        ],
    }


def _path(args: argparse.Namespace, name: str) -> Path:
    """读取必填路径并解析为绝对路径。"""
    value = getattr(args, name, None)
    if not isinstance(value, str) or not value:
        raise ValueError(f"缺少路径参数: {name}")
    return Path(value).expanduser().resolve()


def _required(args: argparse.Namespace, name: str) -> str:
    """读取必填字符串参数。"""
    value = getattr(args, name, None)
    if not isinstance(value, str) or not value:
        raise ValueError(f"缺少参数: {name}")
    return value


def _print_result(args: argparse.Namespace, payload: object, human_text: str) -> None:
    """按 --json 选择输出格式。"""
    use_json = bool(getattr(args, "json", False))
    if use_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(human_text)


if __name__ == "__main__":
    raise SystemExit(main())
