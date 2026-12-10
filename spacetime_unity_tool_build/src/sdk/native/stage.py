"""把 SDK AAR 和 Manifest 片段落地到 Unity 工程。"""

from __future__ import annotations

from dataclasses import dataclass
import filecmp
import os
import shutil
import tempfile
from pathlib import Path

from sdk.native.manifest import UnityManifestMerger
from sdk.native.model import SdkModule


@dataclass(frozen=True, slots=True)
class StageRequest:
    """描述一次 Unity SDK 落地请求。"""

    unity_project: Path
    artifact_root: Path
    modules: tuple[SdkModule, ...]

    def __post_init__(self) -> None:
        """校验工程、产物目录和模块集合。"""
        if not isinstance(self.unity_project, Path) or not self.unity_project.is_absolute():
            raise ValueError("unity_project 必须是绝对 Path")
        if not self.unity_project.is_dir():
            raise ValueError(f"Unity 工程不存在: {self.unity_project}")
        if not isinstance(self.artifact_root, Path) or not self.artifact_root.is_absolute():
            raise ValueError("artifact_root 必须是绝对 Path")
        if not self.artifact_root.is_dir():
            raise ValueError(f"SDK 产物目录不存在: {self.artifact_root}")
        if not isinstance(self.modules, tuple) or not self.modules:
            raise ValueError("modules 必须是非空 tuple")
        if not all(isinstance(module, SdkModule) for module in self.modules):
            raise TypeError("modules 的每项必须是 SdkModule")


@dataclass(frozen=True, slots=True)
class StageResult:
    """保存本次落地的变更文件和 Manifest 路径。"""

    changed_paths: tuple[Path, ...]
    manifest_paths: tuple[Path, ...]


class UnitySdkStager:
    """按模块复制 AAR 并结构化合并 AndroidManifest。"""

    def stage(self, request: StageRequest) -> StageResult:
        """执行落地；失败时恢复本次已修改文件。"""
        if not isinstance(request, StageRequest):
            raise TypeError("request 必须是 StageRequest")
        changed_paths: list[Path] = []
        manifest_paths: list[Path] = []
        with tempfile.TemporaryDirectory(prefix="spacetime-sdk-stage-") as backup_name:
            transaction = _StageTransaction(Path(backup_name))
            try:
                for module in request.modules:
                    module_changes, manifest_path = self._stage_module(
                        request,
                        module,
                        transaction,
                    )
                    changed_paths.extend(module_changes)
                    manifest_paths.append(manifest_path)
            except BaseException:
                transaction.rollback()
                raise
        return StageResult(tuple(changed_paths), tuple(manifest_paths))

    def _stage_module(
        self,
        request: StageRequest,
        module: SdkModule,
        transaction: _StageTransaction,
    ) -> tuple[list[Path], Path]:
        """落地单个模块并返回变更路径。"""
        source_aar = request.artifact_root / module.module_id / module.aar_name
        if not source_aar.is_file():
            raise FileNotFoundError(f"SDK AAR 不存在: {source_aar}")
        target_dir = request.unity_project / module.unity_destination
        target_dir.mkdir(parents=True, exist_ok=True)
        target_aar = target_dir / module.aar_name
        target_manifest = target_dir / "AndroidManifest.xml"
        full_manifest_path = request.artifact_root / module.module_id / "AndroidManifest.xml"
        has_full_manifest = full_manifest_path.is_file()
        existing_manifest = target_manifest.read_bytes() if target_manifest.is_file() else None
        if has_full_manifest:
            merged_manifest = full_manifest_path.read_bytes()
            manifest_mode = "replace"
        else:
            fragments = self._read_fragments(request.artifact_root, module)
            merged_manifest = UnityManifestMerger.merge(existing_manifest, fragments)
            manifest_mode = "merge"
        manifest_mode_path = target_dir / "manifest.mode"
        changed: list[Path] = []
        transaction.backup(target_aar)
        if not _files_equal(source_aar, target_aar):
            _copy_atomic(source_aar, target_aar)
            changed.append(target_aar)
        transaction.backup(target_manifest)
        if existing_manifest != merged_manifest:
            _write_atomic(target_manifest, merged_manifest)
            changed.append(target_manifest)
        transaction.backup(manifest_mode_path)
        mode_content = (manifest_mode + "\n").encode("utf-8")
        existing_mode = manifest_mode_path.read_bytes() if manifest_mode_path.is_file() else None
        if existing_mode != mode_content:
            _write_atomic(manifest_mode_path, mode_content)
            changed.append(manifest_mode_path)
        return changed, target_manifest

    @staticmethod
    def _read_fragments(artifact_root: Path, module: SdkModule) -> tuple[bytes, ...]:
        """读取模块产物目录中的 Manifest 片段。"""
        fragments: list[bytes] = []
        for fragment in module.manifest_fragments:
            path = artifact_root / module.module_id / "manifest" / fragment
            if not path.is_file():
                raise FileNotFoundError(f"Manifest 片段不存在: {path}")
            fragments.append(path.read_bytes())
        return tuple(fragments)


class _StageTransaction:
    """记录目标文件旧内容，失败时按记录恢复。"""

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


def _files_equal(first: Path, second: Path) -> bool:
    """比较两个文件内容，缺失时返回 False。"""
    if not first.is_file() or not second.is_file():
        return False
    return filecmp.cmp(first, second, shallow=False)


def _write_atomic(target: Path, content: bytes) -> None:
    """原子写入文本或二进制内容。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary.exists():
            temporary.unlink()


def _copy_atomic(source: Path, target: Path) -> None:
    """通过临时文件原子复制 AAR。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f".{target.name}.tmp"
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()


__all__ = ["StageRequest", "StageResult", "UnitySdkStager"]
