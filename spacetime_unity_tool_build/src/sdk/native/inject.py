"""把渠道 SDK AAR 和 Manifest 注入 Unity 导出的 Gradle 工程。"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET

from sdk.native.manifest import UnityManifestMerger

_DEPENDENCIES_PATTERN = re.compile(r"(?m)^[ \t]*dependencies[ \t]*\{")
_DEPENDENCY_PREFIXES = ("implementation", "api", "compileOnly", "runtimeOnly")


@dataclass(frozen=True, slots=True)
class GradleInjectionRequest:
    """描述一次渠道 SDK 注入请求。"""

    gradle_project: Path
    androidproj_dir: Path

    def __post_init__(self) -> None:
        """校验导出工程和 AndroidProj 目录。"""
        if not isinstance(self.gradle_project, Path) or not self.gradle_project.is_absolute():
            raise ValueError("gradle_project 必须是绝对 Path")
        if not self.gradle_project.is_dir():
            raise ValueError(f"Gradle 工程不存在: {self.gradle_project}")
        unity_library = self.gradle_project / "unityLibrary"
        if not unity_library.is_dir():
            raise ValueError(f"Gradle 工程缺少 unityLibrary: {unity_library}")
        if not isinstance(self.androidproj_dir, Path) or not self.androidproj_dir.is_absolute():
            raise ValueError("androidproj_dir 必须是绝对 Path")
        if not self.androidproj_dir.is_dir():
            raise ValueError(f"AndroidProj 目录不存在: {self.androidproj_dir}")


@dataclass(frozen=True, slots=True)
class GradleInjectionResult:
    """保存注入的 AAR、构建脚本和 Manifest 路径。"""

    copied_aars: tuple[Path, ...]
    build_gradle_path: Path
    manifest_path: Path
    changed: bool


class UnityGradleSdkInjector:
    """按参考工程流程把 AAR 放进 unityLibrary/libs 并修改构建脚本。"""

    def inject(self, request: GradleInjectionRequest) -> GradleInjectionResult:
        """执行注入；失败时恢复本次修改。"""
        if not isinstance(request, GradleInjectionRequest):
            raise TypeError("request 必须是 GradleInjectionRequest")
        unity_library = request.gradle_project / "unityLibrary"
        build_gradle = _find_build_gradle(unity_library)
        libs_dir = unity_library / "libs"
        manifest_path = unity_library / "src" / "main" / "AndroidManifest.xml"
        aar_paths = tuple(
            sorted(request.androidproj_dir.glob("*.aar"), key=lambda path: path.name.encode("utf-8"))
        )
        gradle_config_dependencies = _read_gradle_config(request.androidproj_dir / "gradle.config")
        existing_build = build_gradle.read_text(encoding="utf-8")
        new_build = _ensure_flat_dir(existing_build)
        aar_dependencies = tuple(
            f"implementation(name: '{path.stem}', ext: 'aar')" for path in aar_paths
        )
        new_build = _add_dependencies(
            new_build,
            aar_dependencies + gradle_config_dependencies,
        )
        manifest_mode = _read_manifest_mode(request.androidproj_dir)
        if manifest_mode == "replace":
            new_build = _disable_library_build_config(new_build)
        sdk_manifest_path = request.androidproj_dir / "AndroidManifest.xml"
        new_manifest = _merge_manifest(manifest_path, sdk_manifest_path)
        changed = False
        with tempfile.TemporaryDirectory(prefix="spacetime-sdk-inject-") as backup_name:
            transaction = _InjectionTransaction(Path(backup_name))
            try:
                transaction.backup(build_gradle)
                transaction.backup(manifest_path)
                created_aars: list[Path] = []
                for aar_path in aar_paths:
                    target = libs_dir / aar_path.name
                    transaction.backup(target)
                    if not _files_equal(aar_path, target):
                        libs_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(aar_path, target)
                        created_aars.append(target)
                        changed = True
                if new_build != existing_build:
                    _write_text(build_gradle, new_build)
                    changed = True
                if new_manifest is not None and new_manifest != manifest_path.read_bytes():
                    _write_bytes(manifest_path, new_manifest)
                    changed = True
            except BaseException:
                transaction.rollback()
                raise
        return GradleInjectionResult(
            tuple(libs_dir / path.name for path in aar_paths),
            build_gradle,
            manifest_path,
            changed,
        )


class _InjectionTransaction:
    """记录注入目标旧内容，失败时恢复。"""

    def __init__(self, backup_root: Path) -> None:
        """保存备份根目录。"""
        self._backup_root = backup_root
        self._backups: dict[Path, Path | None] = {}

    def backup(self, target: Path) -> None:
        """在第一次写入前备份目标文件。"""
        if target in self._backups:
            return
        if not target.is_file():
            self._backups[target] = None
            return
        backup_path = self._backup_root / str(len(self._backups))
        shutil.copy2(target, backup_path)
        self._backups[target] = backup_path

    def rollback(self) -> None:
        """恢复所有已备份文件并删除本次新建文件。"""
        for target, backup_path in self._backups.items():
            if backup_path is None:
                if target.exists():
                    target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_path, target)


def _find_build_gradle(unity_library: Path) -> Path:
    """定位 unityLibrary 的 Groovy 构建脚本。"""
    groovy_path = unity_library / "build.gradle"
    if groovy_path.is_file():
        return groovy_path
    kotlin_path = unity_library / "build.gradle.kts"
    if kotlin_path.is_file():
        raise ValueError("暂不支持 Kotlin DSL 的 build.gradle.kts")
    raise FileNotFoundError(f"缺少 unityLibrary/build.gradle: {unity_library}")


def _read_gradle_config(path: Path) -> tuple[str, ...]:
    """读取简化后的 gradle.config 依赖行。"""
    if not path.is_file():
        return ()
    dependencies: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if not line.startswith(_DEPENDENCY_PREFIXES):
            raise ValueError(f"gradle.config 不支持的行: {line}")
        dependencies.append(line)
    return tuple(dependencies)


def _ensure_flat_dir(content: str) -> str:
    """确保 unityLibrary 能从 libs 目录解析 AAR。"""
    if "flatDir" in content:
        return content
    flat_dir_block = (
        "repositories {\n"
        "    flatDir {\n"
        "        dirs 'libs'\n"
        "    }\n"
        "}\n\n"
    )
    match = _DEPENDENCIES_PATTERN.search(content)
    if match is None:
        return content + "\n" + flat_dir_block
    return content[: match.start()] + flat_dir_block + content[match.start() :]


def _add_dependencies(content: str, dependencies: tuple[str, ...]) -> str:
    """把缺失的依赖行插入 dependencies 块。"""
    missing = tuple(
        dependency for dependency in dependencies if dependency not in content
    )
    if not missing:
        return content
    match = _DEPENDENCIES_PATTERN.search(content)
    if match is None:
        lines = "\n".join("    " + dependency for dependency in missing)
        return content + "\n\ndependencies {\n" + lines + "\n}\n"
    open_index = content.find("{", match.start())
    close_index = _find_matching_brace(content, open_index)
    lines = "".join("    " + dependency + "\n" for dependency in missing)
    return content[:close_index] + lines + content[close_index:]


def _find_matching_brace(content: str, open_index: int) -> int:
    """从 opening brace 开始查找匹配的 closing brace。"""
    depth = 0
    index = open_index
    quote: str | None = None
    while index < len(content):
        char = content[index]
        if quote is not None:
            if char == quote and content[index - 1] != "\\":
                quote = None
        elif char in {"'", '"'}:
            quote = char
        elif char == "/" and index + 1 < len(content) and content[index + 1] == "/":
            newline = content.find("\n", index)
            if newline < 0:
                return len(content) - 1
            index = newline
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise ValueError("build.gradle 的 dependencies 块没有闭合")


def _read_manifest_mode(androidproj_dir: Path) -> str:
    """读取 stage 写出的 manifest.mode，缺省按 merge 处理。"""
    mode_path = androidproj_dir / "manifest.mode"
    if not mode_path.is_file():
        return "merge"
    mode = mode_path.read_text(encoding="utf-8").strip()
    if mode not in {"merge", "replace"}:
        raise ValueError(f"manifest.mode 不支持: {mode}")
    return mode


def _disable_library_build_config(content: str) -> str:
    """完整 Manifest 会改变 unityLibrary 包名，关闭其 BuildConfig 避免重复类。"""
    if "buildConfig false" in content or "buildConfig = false" in content:
        return content
    block = (
        "\n// 完整 Manifest 注入后关闭 unityLibrary BuildConfig，避免与 launcher 重复。\n"
        "android {\n"
        "    buildFeatures {\n"
        "        buildConfig false\n"
        "    }\n"
        "}\n"
    )
    return content + block


def _merge_manifest(manifest_path: Path, sdk_manifest_path: Path) -> bytes | None:
    """把 AndroidProj Manifest 的权限和 application 子节点合并到 Unity Manifest。"""
    if not sdk_manifest_path.is_file():
        return None
    sdk_manifest = sdk_manifest_path.read_bytes()
    mode = _read_manifest_mode(sdk_manifest_path.parent)
    if mode == "replace":
        return sdk_manifest
    fragment = _manifest_fragment(sdk_manifest)
    existing = manifest_path.read_bytes() if manifest_path.is_file() else None
    merged = UnityManifestMerger.merge(existing, (fragment,))
    return merged


def _manifest_fragment(sdk_manifest: bytes) -> bytes:
    """把完整 AndroidManifest 转换为可合并的片段。"""
    try:
        root = ET.fromstring(sdk_manifest)
    except ET.ParseError as exc:
        raise ValueError("AndroidProj/AndroidManifest.xml 无法解析") from exc
    parts: list[str] = []
    for child in list(root):
        tag = _local_name(child.tag)
        if tag == "application":
            for app_child in list(child):
                parts.append(ET.tostring(app_child, encoding="unicode"))
        else:
            parts.append(ET.tostring(child, encoding="unicode"))
    return "".join(parts).encode("utf-8")


def _local_name(tag: str) -> str:
    """返回去除命名空间后的标签名。"""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _files_equal(first: Path, second: Path) -> bool:
    """比较两个文件内容，缺失时返回 False。"""
    if not first.is_file() or not second.is_file():
        return False
    return first.read_bytes() == second.read_bytes()


def _write_text(path: Path, content: str) -> None:
    """原子写入 UTF-8 文本。"""
    _write_bytes(path, content.encode("utf-8"))


def _write_bytes(path: Path, content: bytes) -> None:
    """原子写入二进制内容。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary.exists():
            temporary.unlink()


__all__ = [
    "GradleInjectionRequest",
    "GradleInjectionResult",
    "UnityGradleSdkInjector",
]
