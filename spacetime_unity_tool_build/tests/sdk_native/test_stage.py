from __future__ import annotations

from pathlib import Path

import pytest

from sdk.native.manifest import ManifestMergeError
from sdk.native.model import SdkModule, SdkModuleKind
from sdk.native.stage import StageRequest, UnitySdkStager


def _module() -> SdkModule:
    return SdkModule(
        module_id="pay.alipay",
        gradle_path=":pay:alipay",
        kind=SdkModuleKind.PAYMENT,
        aar_name="pay-alipay.aar",
        unity_destination="SDK/PayAlipay/AndroidProj",
        manifest_fragments=("UnityManifestActivity.txt", "UnityManifestPermission.txt"),
    )


def _prepare(tmp_path: Path) -> tuple[Path, Path]:
    unity_project = tmp_path / "project"
    unity_project.mkdir()
    artifact_root = tmp_path / "artifacts"
    module_root = artifact_root / "pay.alipay"
    (module_root / "manifest").mkdir(parents=True)
    (module_root / "pay-alipay.aar").write_bytes(b"aar-bytes")
    (module_root / "manifest" / "UnityManifestActivity.txt").write_text(
        '<activity android:name=".PayActivity" android:exported="true"/>',
        encoding="utf-8",
    )
    (module_root / "manifest" / "UnityManifestPermission.txt").write_text(
        '<uses-permission android:name="android.permission.INTERNET"/>',
        encoding="utf-8",
    )
    return unity_project, artifact_root


def test_stage_copies_aar_and_merges_manifest(tmp_path: Path) -> None:
    unity_project, artifact_root = _prepare(tmp_path)
    result = UnitySdkStager().stage(StageRequest(unity_project, artifact_root, (_module(),)))
    target_dir = unity_project / "SDK" / "PayAlipay" / "AndroidProj"
    assert (target_dir / "pay-alipay.aar").read_bytes() == b"aar-bytes"
    manifest = (target_dir / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert "android.permission.INTERNET" in manifest
    assert ".PayActivity" in manifest
    assert len(result.changed_paths) == 3


def test_stage_is_idempotent(tmp_path: Path) -> None:
    unity_project, artifact_root = _prepare(tmp_path)
    stager = UnitySdkStager()
    stager.stage(StageRequest(unity_project, artifact_root, (_module(),)))
    second = stager.stage(StageRequest(unity_project, artifact_root, (_module(),)))
    assert second.changed_paths == ()


def test_stage_rejects_manifest_conflict_without_overwriting(tmp_path: Path) -> None:
    unity_project, artifact_root = _prepare(tmp_path)
    target_dir = unity_project / "SDK" / "PayAlipay" / "AndroidProj"
    target_dir.mkdir(parents=True)
    existing = (
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application><activity android:name=".PayActivity" android:exported="false"/>'
        "</application></manifest>"
    )
    manifest_path = target_dir / "AndroidManifest.xml"
    manifest_path.write_text(existing, encoding="utf-8")
    with pytest.raises(ManifestMergeError):
        UnitySdkStager().stage(StageRequest(unity_project, artifact_root, (_module(),)))
    assert manifest_path.read_text(encoding="utf-8") == existing

def test_stage_uses_full_manifest_when_present(tmp_path: Path) -> None:
    unity_project, artifact_root = _prepare(tmp_path)
    full_manifest = (
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application android:name="com.test.App">'
        '<activity android:name="com.test.MainActivity"/>'
        "</application></manifest>"
    )
    (artifact_root / "pay.alipay" / "AndroidManifest.xml").write_text(
        full_manifest, encoding="utf-8"
    )
    UnitySdkStager().stage(StageRequest(unity_project, artifact_root, (_module(),)))
    target = unity_project / "SDK" / "PayAlipay" / "AndroidProj"
    assert (target / "AndroidManifest.xml").read_text(encoding="utf-8") == full_manifest
    assert (target / "manifest.mode").read_text(encoding="utf-8").strip() == "replace"
