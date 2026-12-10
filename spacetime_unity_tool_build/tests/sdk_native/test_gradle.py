from __future__ import annotations

from pathlib import Path

import pytest

from sdk.native.gradle import (
    GradleBuildError,
    GradleBuildRequest,
    GradleModuleBuilder,
    GradleRunner,
)
from sdk.native.model import SdkModule, SdkModuleKind


class _FakeRunner(GradleRunner):
    def __init__(self, exit_code: int = 0) -> None:
        self.exit_code = exit_code
        self.command: tuple[str, ...] = ()
        self.cwd: Path | None = None

    def run(
        self,
        command: tuple[str, ...],
        cwd: Path,
        stdout_path: Path,
        stderr_path: Path,
        timeout_seconds: float,
    ) -> int:
        self.command = command
        self.cwd = cwd
        stdout_path.write_text("stdout", encoding="utf-8")
        stderr_path.write_text("stderr", encoding="utf-8")
        if self.exit_code == 0:
            aar_path = cwd / "pay" / "alipay" / "build" / "outputs" / "aar" / "pay-alipay.aar"
            aar_path.parent.mkdir(parents=True, exist_ok=True)
            aar_path.write_bytes(b"fake-aar")
            unity_manifest_path = cwd / "pay" / "alipay" / "UnityManifest.xml"
            unity_manifest_path.write_text("<manifest/>", encoding="utf-8")
            fragment_path = cwd / "pay" / "alipay" / "UnityManifestPermission.txt"
            fragment_path.write_text("<uses-permission android:name=\"android.permission.INTERNET\"/>", encoding="utf-8")
        return self.exit_code


def _module() -> SdkModule:
    return SdkModule(
        module_id="pay.alipay",
        gradle_path=":pay:alipay",
        kind=SdkModuleKind.PAYMENT,
        aar_name="pay-alipay.aar",
        unity_destination="SDK/PayAlipay/AndroidProj",
        manifest_fragments=("UnityManifestPermission.txt",),
    )


def test_build_uses_fixed_task_and_collects_artifacts(tmp_path: Path) -> None:
    android_root = tmp_path / "android"
    android_root.mkdir()
    gradle = tmp_path / "gradle.bat"
    gradle.write_text("fake", encoding="utf-8")
    runner = _FakeRunner()
    builder = GradleModuleBuilder(runner)
    request = GradleBuildRequest(gradle, android_root, tmp_path / "artifacts", _module())
    result = builder.build(request)
    assert runner.command[1] == ":pay:alipay:assembleRelease"
    assert result.aar_path.is_file()
    assert result.aar_sha256
    assert (tmp_path / "artifacts" / "pay.alipay" / "AndroidManifest.xml").is_file()
    assert (tmp_path / "artifacts" / "pay.alipay" / "manifest" / "UnityManifestPermission.txt").is_file()


def test_build_raises_on_nonzero_exit(tmp_path: Path) -> None:
    android_root = tmp_path / "android"
    android_root.mkdir()
    gradle = tmp_path / "gradle.bat"
    gradle.write_text("fake", encoding="utf-8")
    builder = GradleModuleBuilder(_FakeRunner(exit_code=1))
    request = GradleBuildRequest(gradle, android_root, tmp_path / "artifacts", _module())
    with pytest.raises(GradleBuildError):
        builder.build(request)
