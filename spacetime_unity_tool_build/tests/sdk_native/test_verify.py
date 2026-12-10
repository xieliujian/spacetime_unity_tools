from __future__ import annotations

from pathlib import Path
import zipfile

from sdk.native.model import SdkModule, SdkModuleKind
from sdk.native.planner import SdkModulePlan
from sdk.native.stage import StageRequest, UnitySdkStager
from sdk.native.verify import SdkVerifier, SdkVerifyRequest


def _module() -> SdkModule:
    return SdkModule(
        module_id="pay.alipay",
        gradle_path=":pay:alipay",
        kind=SdkModuleKind.PAYMENT,
        aar_name="pay-alipay.aar",
        unity_destination="SDK/PayAlipay/AndroidProj",
        manifest_fragments=("UnityManifestPermission.txt",),
        abis=("arm64-v8a",),
    )


def _prepare(tmp_path: Path) -> tuple[Path, Path, SdkModule]:
    unity_project = tmp_path / "project"
    unity_project.mkdir()
    artifact_root = tmp_path / "artifacts"
    module_root = artifact_root / "pay.alipay"
    (module_root / "manifest").mkdir(parents=True)
    aar_path = module_root / "pay-alipay.aar"
    with zipfile.ZipFile(aar_path, "w") as archive:
        archive.writestr("classes.jar", b"classes")
        archive.writestr("AndroidManifest.xml", b"<manifest/>")
        archive.writestr("jni/arm64-v8a/libpay.so", b"so")
    (module_root / "manifest" / "UnityManifestPermission.txt").write_text(
        '<uses-permission android:name="android.permission.INTERNET"/>',
        encoding="utf-8",
    )
    return unity_project, artifact_root, _module()


def test_verify_accepts_staged_module(tmp_path: Path) -> None:
    unity_project, artifact_root, module = _prepare(tmp_path)
    plan = SdkModulePlan((module,), "0" * 64)
    UnitySdkStager().stage(StageRequest(unity_project, artifact_root, (module,)))
    report = SdkVerifier().verify(SdkVerifyRequest(unity_project, artifact_root, plan))
    assert report.ok


def test_verify_reports_missing_classes(tmp_path: Path) -> None:
    unity_project, artifact_root, module = _prepare(tmp_path)
    plan = SdkModulePlan((module,), "0" * 64)
    UnitySdkStager().stage(StageRequest(unity_project, artifact_root, (module,)))
    aar_path = unity_project / "SDK" / "PayAlipay" / "AndroidProj" / "pay-alipay.aar"
    with zipfile.ZipFile(aar_path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"<manifest/>")
    report = SdkVerifier().verify(SdkVerifyRequest(unity_project, artifact_root, plan))
    codes = {issue.code for issue in report.issues}
    assert "aar.classes_missing" in codes
    assert "aar.abi_missing" in codes
