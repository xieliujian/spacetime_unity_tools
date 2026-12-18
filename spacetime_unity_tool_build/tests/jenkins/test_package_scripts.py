"""验证 Jenkins Android/iOS 打包辅助函数的平台路径与 Gradle 镜像注入。"""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import struct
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


def test_ios_signed_build_enables_apple_auto_signing(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """验证签名构建使用指定设备并允许 Apple 自动登记设备和更新描述文件。"""
    monkeypatch.setenv("IOS_TEAM_ID", "K4SC7QF5AD")
    monkeypatch.setenv("IOS_DEVICE_ID", "00008101-TESTDEVICE")
    monkeypatch.delenv("IOS_PROVISIONING_PROFILE_SPECIFIER", raising=False)
    captured: list[list[str]] = []

    def fake_run(
        command: list[str],
        cwd: Path,
        extra_env: dict[str, str] | None = None,
        log_path: Path | None = None,
    ) -> None:
        captured.append(list(command))
        if "-exportArchive" in command:
            export_dir = Path(command[command.index("-exportPath") + 1])
            export_dir.mkdir(parents=True, exist_ok=True)
            (export_dir / "exported.ipa").write_bytes(b"ipa")

    monkeypatch.setattr(IOS_SCRIPT, "_run", fake_run)
    xcodeproj = tmp_path / "Unity-iPhone.xcodeproj"
    xcodeproj.mkdir()
    (xcodeproj / "project.pbxproj").write_text(
        "ProvisioningStyle = Manual;\n", encoding="utf-8"
    )
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    config_path = tmp_path / "BuildConfig.json"
    config_path.write_text('{"bundleIdentifier": "com.spacetime.template"}', encoding="utf-8")

    result = IOS_SCRIPT._build_signed_ipa(
        xcodeproj,
        project_dir,
        out_dir,
        out_dir / "ipa",
        "Release",
        Path("/usr/bin/xcodebuild"),
        tmp_path / "xcode.log",
        config_path,
    )

    assert result.name == "exported.ipa"
    archive = captured[0]
    assert "-scheme" in archive
    assert "-destination" in archive
    assert "platform=iOS,id=00008101-TESTDEVICE" in archive
    assert "-allowProvisioningUpdates" in archive
    assert "-allowProvisioningDeviceRegistration" in archive
    assert "DEVELOPMENT_TEAM=K4SC7QF5AD" in archive
    assert "CODE_SIGN_STYLE=Automatic" in archive
    assert "-allowProvisioningUpdates" in captured[1]
    assert "ProvisioningStyle = Automatic;" in (xcodeproj / "project.pbxproj").read_text(
        encoding="utf-8"
    )


def test_ios_launch_screen_uses_first_splash_image(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """验证 iOS 启动屏使用健康游戏忠告首图，并更新为 1920x1080 居中白底。"""
    splash_source = tmp_path / "lingren_sdk_logo_cg2.png"
    splash_source.write_bytes(b"source-splash")
    launch_png = (
        b"\x89PNG\r\n\x1a\n"
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + struct.pack(">II", 1920, 1080)
        + bytes(8)
    )

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    for file_name in IOS_SCRIPT.IOS_LAUNCH_IMAGE_FILES:
        (project_dir / file_name).write_bytes(b"placeholder")
    created: list[tuple[Path, Path]] = []

    def fake_create(source: Path, target: Path) -> None:
        created.append((source, target))
        target.write_bytes(launch_png)

    monkeypatch.setattr(IOS_SCRIPT, "_create_ios_launch_image", fake_create)
    storyboard = project_dir / "LaunchScreen-iPhone.storyboard"
    storyboard.write_text(
        '<imageView contentMode="scaleAspectFill" image="LaunchScreen-iPhonePortrait.png"/>'
        '<image name="LaunchScreen-iPhonePortrait.png" width="1242" height="2208"/>',
        encoding="utf-8",
    )
    with (project_dir / "Info.plist").open("wb") as info_file:
        plistlib.dump(
            {
                "CFBundleIdentifier": "com.spacetime.template",
                "UILaunchStoryboardName": "LaunchScreen-iPhone",
                "UILaunchStoryboardName~iphone": "LaunchScreen-iPhone",
                "UILaunchStoryboardName~ipad": "LaunchScreen-iPad",
            },
            info_file,
        )
    (project_dir / IOS_SCRIPT.IOS_LAUNCH_ASSET_CATALOG_RELATIVE).mkdir(parents=True)

    IOS_SCRIPT._apply_ios_launch_splash(project_dir, splash_source)

    assert created == [(splash_source, project_dir / IOS_SCRIPT.IOS_LAUNCH_IMAGE_FILES[0])]
    for file_name in IOS_SCRIPT.IOS_LAUNCH_IMAGE_FILES:
        assert (project_dir / file_name).read_bytes() == launch_png
    updated = storyboard.read_text(encoding="utf-8")
    assert 'contentMode="scaleAspectFill"' in updated
    assert 'width="1920" height="1080"' in updated
    assert 'width="1242" height="2208"' not in updated
    with (project_dir / "Info.plist").open("rb") as info_file:
        info = plistlib.load(info_file)
    assert not any(key.startswith("UILaunchStoryboardName") for key in info)
    assert info["UILaunchScreen"] == {
        "UIImageName": "LaunchScreen-iPhonePortrait.png",
        "UIColorName": "LaunchBackground",
        "UIImageRespectsSafeAreaInsets": False,
    }
    colorset_path = (
        project_dir
        / IOS_SCRIPT.IOS_LAUNCH_ASSET_CATALOG_RELATIVE
        / "LaunchBackground.colorset"
        / "Contents.json"
    )
    colorset = json.loads(colorset_path.read_text(encoding="utf-8"))
    assert len(colorset["colors"]) == 2
    assert all(
        color["color"]["components"]["red"] == "1.000" for color in colorset["colors"]
    )
