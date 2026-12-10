from __future__ import annotations

from pathlib import Path

import pytest

from sdk.native.inject import GradleInjectionRequest, UnityGradleSdkInjector


def _prepare(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    project = tmp_path / "gradle"
    unity_library = project / "unityLibrary"
    (unity_library / "src" / "main").mkdir(parents=True)
    (unity_library / "libs").mkdir()
    build_gradle = unity_library / "build.gradle"
    build_gradle.write_text(
        "apply plugin: 'com.android.library'\n\n"
        "dependencies {\n"
        "    implementation fileTree(dir: 'libs', include: ['*.jar'])\n"
        "}\n",
        encoding="utf-8",
    )
    manifest = unity_library / "src" / "main" / "AndroidManifest.xml"
    manifest.write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application android:name=".UnityApp"/></manifest>',
        encoding="utf-8",
    )
    androidproj = tmp_path / "AndroidProj"
    androidproj.mkdir()
    (androidproj / "sdkbase.aar").write_bytes(b"aar-bytes")
    (androidproj / "AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<uses-permission android:name="android.permission.INTERNET"/>'
        '<application><activity android:name=".PayActivity"/></application>'
        "</manifest>",
        encoding="utf-8",
    )
    (androidproj / "gradle.config").write_text(
        "implementation 'com.example:pay:1.0'\n",
        encoding="utf-8",
    )
    return project, androidproj, build_gradle, manifest


def test_inject_copies_aar_and_updates_gradle_and_manifest(tmp_path: Path) -> None:
    project, androidproj, build_gradle, manifest = _prepare(tmp_path)
    result = UnityGradleSdkInjector().inject(GradleInjectionRequest(project, androidproj))
    assert result.changed
    assert (project / "unityLibrary" / "libs" / "sdkbase.aar").read_bytes() == b"aar-bytes"
    build_text = build_gradle.read_text(encoding="utf-8")
    assert "implementation(name: 'sdkbase', ext: 'aar')" in build_text
    assert "com.example:pay:1.0" in build_text
    assert "flatDir" in build_text
    manifest_text = manifest.read_text(encoding="utf-8")
    assert "android.permission.INTERNET" in manifest_text
    assert ".PayActivity" in manifest_text
    assert ".UnityApp" in manifest_text


def test_inject_is_idempotent(tmp_path: Path) -> None:
    project, androidproj, _, _ = _prepare(tmp_path)
    injector = UnityGradleSdkInjector()
    injector.inject(GradleInjectionRequest(project, androidproj))
    second = injector.inject(GradleInjectionRequest(project, androidproj))
    assert not second.changed


def test_inject_requires_unity_library(tmp_path: Path) -> None:
    project = tmp_path / "gradle"
    project.mkdir()
    androidproj = tmp_path / "AndroidProj"
    androidproj.mkdir()
    with pytest.raises(ValueError):
        GradleInjectionRequest(project, androidproj)

def test_inject_replaces_manifest_when_mode_is_replace(tmp_path: Path) -> None:
    project, androidproj, build_gradle, manifest = _prepare(tmp_path)
    full_manifest = (
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application android:name="com.test.App">'
        '<activity android:name="com.test.MainActivity"/>'
        "</application></manifest>"
    )
    (androidproj / "AndroidManifest.xml").write_text(full_manifest, encoding="utf-8")
    (androidproj / "manifest.mode").write_text("replace\n", encoding="utf-8")
    UnityGradleSdkInjector().inject(GradleInjectionRequest(project, androidproj))
    assert manifest.read_text(encoding="utf-8") == full_manifest
    assert "buildConfig false" in build_gradle.read_text(encoding="utf-8")
