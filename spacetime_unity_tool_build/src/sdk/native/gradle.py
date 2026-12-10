"""通过固定 Gradle 参数构建 SDK 模块并收集 AAR。"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import shutil
import subprocess
from typing import Protocol

from sdk.native.model import SdkModule


class GradleBuildError(RuntimeError):
    """表示 Gradle 构建失败、超时或产物缺失。"""


class GradleRunner(Protocol):
    """Gradle 子进程执行端口，便于测试替换。"""

    def run(
        self,
        command: tuple[str, ...],
        cwd: Path,
        stdout_path: Path,
        stderr_path: Path,
        timeout_seconds: float,
    ) -> int:
        """执行固定命令并返回退出码。"""
        ...


class SubprocessGradleRunner:
    """使用 subprocess 执行 Gradle 的默认端口实现。"""

    def run(
        self,
        command: tuple[str, ...],
        cwd: Path,
        stdout_path: Path,
        stderr_path: Path,
        timeout_seconds: float,
    ) -> int:
        """执行命令并把 stdout/stderr 写入日志文件。"""
        try:
            with stdout_path.open("wb") as stdout_file:
                with stderr_path.open("wb") as stderr_file:
                    completed = subprocess.run(
                        list(command),
                        cwd=cwd,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        timeout=timeout_seconds,
                        check=False,
                    )
        except subprocess.TimeoutExpired as exc:
            raise GradleBuildError(f"Gradle 构建超时: {cwd}") from exc
        except OSError as exc:
            raise GradleBuildError(f"Gradle 无法启动: {exc}") from exc
        return completed.returncode


@dataclass(frozen=True, slots=True)
class GradleBuildRequest:
    """描述一次单模块 Gradle 构建。"""

    gradle_executable: Path
    android_root: Path
    output_root: Path
    module: SdkModule
    timeout_seconds: float = 1800.0

    def __post_init__(self) -> None:
        """校验可执行文件、Android 根目录和超时。"""
        if not isinstance(self.gradle_executable, Path) or not self.gradle_executable.is_absolute():
            raise ValueError("gradle_executable 必须是绝对 Path")
        if not self.gradle_executable.is_file():
            raise ValueError(f"Gradle 可执行文件不存在: {self.gradle_executable}")
        if not isinstance(self.android_root, Path) or not self.android_root.is_absolute():
            raise ValueError("android_root 必须是绝对 Path")
        if not self.android_root.is_dir():
            raise ValueError(f"Android 根目录不存在: {self.android_root}")
        if not isinstance(self.output_root, Path) or not self.output_root.is_absolute():
            raise ValueError("output_root 必须是绝对 Path")
        if not isinstance(self.module, SdkModule):
            raise TypeError("module 必须是 SdkModule")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须是正数")


@dataclass(frozen=True, slots=True)
class GradleBuildResult:
    """保存构建命令、AAR 摘要和日志路径。"""

    module_id: str
    aar_path: Path
    aar_sha256: str
    command: tuple[str, ...]
    stdout_path: Path
    stderr_path: Path


class GradleCommandBuilder:
    """生成只包含白名单参数的 Gradle 命令。"""

    @staticmethod
    def build(module: SdkModule) -> tuple[str, ...]:
        """返回模块 assemble 任务和固定日志参数。"""
        if not isinstance(module, SdkModule):
            raise TypeError("module 必须是 SdkModule")
        command = (
            module.assemble_task,
            "--no-daemon",
            "--console=plain",
            "--stacktrace",
        )
        return command


class GradleModuleBuilder:
    """执行 Gradle 构建并把 AAR 与 Manifest 片段写入隔离输出目录。"""

    def __init__(self, runner: GradleRunner | None = None) -> None:
        """绑定 Gradle 执行端口。"""
        if runner is None:
            runner = SubprocessGradleRunner()
        self._runner = runner

    def build(self, request: GradleBuildRequest) -> GradleBuildResult:
        """构建单个模块并收集产物。"""
        if not isinstance(request, GradleBuildRequest):
            raise TypeError("request 必须是 GradleBuildRequest")
        output_root = request.output_root
        output_root.mkdir(parents=True, exist_ok=True)
        module_output = output_root / request.module.module_id
        module_output.mkdir(parents=True, exist_ok=True)
        log_root = output_root / "_logs"
        log_root.mkdir(parents=True, exist_ok=True)
        stdout_path = log_root / f"{request.module.module_id}.stdout.log"
        stderr_path = log_root / f"{request.module.module_id}.stderr.log"
        gradle_args = GradleCommandBuilder.build(request.module)
        command = (str(request.gradle_executable), *gradle_args)
        exit_code = self._runner.run(
            command,
            request.android_root,
            stdout_path,
            stderr_path,
            request.timeout_seconds,
        )
        if exit_code != 0:
            raise GradleBuildError(
                f"Gradle 构建失败: module={request.module.module_id}, exit_code={exit_code}"
            )
        source_aar = (
            request.android_root
            / request.module.gradle_project_dir
            / "build"
            / "outputs"
            / "aar"
            / request.module.aar_name
        )
        if not source_aar.is_file():
            raise GradleBuildError(f"Gradle 未生成 AAR: {source_aar}")
        target_aar = module_output / request.module.aar_name
        shutil.copy2(source_aar, target_aar)
        self._copy_manifest_fragments(request, module_output)
        aar_sha256 = _sha256_file(target_aar)
        return GradleBuildResult(
            request.module.module_id,
            target_aar,
            aar_sha256,
            command,
            stdout_path,
            stderr_path,
        )

    @staticmethod
    def _copy_manifest_fragments(
        request: GradleBuildRequest,
        module_output: Path,
    ) -> None:
        """把模块目录中的 Manifest 完整文件和片段复制到隔离输出目录。"""
        source_root = request.android_root / request.module.gradle_project_dir
        unity_manifest = source_root / "UnityManifest.xml"
        if unity_manifest.is_file():
            shutil.copy2(unity_manifest, module_output / "AndroidManifest.xml")
        if not request.module.manifest_fragments:
            return
        target_root = module_output / "manifest"
        target_root.mkdir(parents=True, exist_ok=True)
        for fragment in request.module.manifest_fragments:
            source = source_root / fragment
            if not source.is_file():
                raise GradleBuildError(f"Manifest 片段不存在: {source}")
            shutil.copy2(source, target_root / fragment)


def _sha256_file(path: Path) -> str:
    """计算文件 SHA-256。"""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = [
    "GradleBuildError",
    "GradleBuildRequest",
    "GradleBuildResult",
    "GradleCommandBuilder",
    "GradleModuleBuilder",
    "GradleRunner",
    "SubprocessGradleRunner",
]
