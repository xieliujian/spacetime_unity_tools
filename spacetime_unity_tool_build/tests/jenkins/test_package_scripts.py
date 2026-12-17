"""验证 Jenkins Android/iOS 打包辅助函数的平台路径与 Gradle 镜像注入。"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
JENKINS_DIR = PROJECT_ROOT / "jenkins"
SRC_DIR = PROJECT_ROOT / "src"
for module_path in (str(JENKINS_DIR), str(SRC_DIR)):
    if module_path not in sys.path:
        sys.path.insert(0, module_path)


def _load_script(name: str, filename: str) -> Any:
    """按文件路径加载 Jenkins 打包脚本，供纯函数单测复用。"""
    spec = importlib.util.spec_from_file_location(name, JENKINS_DIR / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ANDROID_SCRIPT = _load_script("jenkins_run_package_android", "run_package_android.py")
IOS_SCRIPT = _load_script("jenkins_run_package_ios", "run_package_ios.py")


def test_configure_gradle_mirrors_inserts_mirrors_before_official_repositories(tmp_path: Path) -> None:
    """验证临时 Gradle 设置优先使用阿里云镜像、保留官方源作回退且重复调用幂等。"""
    settings = tmp_path / "settings.gradle"
    original = """pluginManagement {
    repositories {
        gradlePluginPortal()
        google()
        mavenCentral()
    }
}
dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
    }
}
"""
    settings.write_text(original, encoding="utf-8")
    old_value = os.environ.get("GRADLE_CN_MIRROR")
    os.environ["GRADLE_CN_MIRROR"] = "true"
    try:
        ANDROID_SCRIPT._configure_gradle_mirrors(tmp_path)
        first = settings.read_text(encoding="utf-8")
        ANDROID_SCRIPT._configure_gradle_mirrors(tmp_path)
        second = settings.read_text(encoding="utf-8")
    finally:
        if old_value is None:
            os.environ.pop("GRADLE_CN_MIRROR", None)
        else:
            os.environ["GRADLE_CN_MIRROR"] = old_value

    assert first == second
    assert first.count(ANDROID_SCRIPT.GRADLE_MIRROR_MARKER) == 2
    assert first.index(ANDROID_SCRIPT.GRADLE_MIRROR_GOOGLE) < first.index("google()")
    assert first.index(ANDROID_SCRIPT.GRADLE_MIRROR_PLUGIN) < first.index("gradlePluginPortal()")


def test_ios_project_discovery_prefers_unity_phone_project(tmp_path: Path) -> None:
    """验证 Unity 导出目录同时存在多个工程时优先定位 Unity-iPhone.xcodeproj。"""
    (tmp_path / "Other.xcodeproj").mkdir()
    expected = tmp_path / "Unity-iPhone.xcodeproj"
    expected.mkdir()

    assert IOS_SCRIPT._find_xcodeproj(tmp_path) == expected


def test_download_publisher_points_to_shared_ruby_tool() -> None:
    """验证 Android 与 iOS 打包脚本发布到同一个下载站工具。"""
    assert ANDROID_SCRIPT.DOWNLOAD_PUBLISHER.is_file()
    assert IOS_SCRIPT.DOWNLOAD_PUBLISHER == ANDROID_SCRIPT.DOWNLOAD_PUBLISHER


def test_ios_xcode_preflight_reports_license_command_on_failure() -> None:
    """验证 Xcode 预检失败时给出许可接受命令，成功时直接通过。"""
    IOS_SCRIPT._ensure_xcode_ready(Path("/usr/bin/true"))
    error = None
    try:
        IOS_SCRIPT._ensure_xcode_ready(Path("/usr/bin/false"))
    except RuntimeError as caught:
        error = caught
    assert error is not None
    assert "sudo xcodebuild -license accept" in str(error)


def test_ios_ipa_names_distinguish_debug_release_and_signing_mode() -> None:
    """验证 iOS 包名明确区分 Debug/Release 以及是否未签名。"""
    timestamp = "2026_12_18_000130"
    assert IOS_SCRIPT._build_ipa_name(timestamp, "debug", "unsigned") == (
        "game_2026_12_18_000130_debug_unsigned.ipa",
        "debug_unsigned",
    )
    assert IOS_SCRIPT._build_ipa_name(timestamp, "release", "unsigned") == (
        "game_2026_12_18_000130_release_unsigned.ipa",
        "release_unsigned",
    )
    assert IOS_SCRIPT._build_ipa_name(timestamp, "release", "signed") == (
        "game_2026_12_18_000130_release.ipa",
        "release",
    )
