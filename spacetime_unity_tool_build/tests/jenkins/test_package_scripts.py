"""验证 Jenkins Android/iOS 打包辅助函数的平台路径与 Gradle 镜像注入。"""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import subprocess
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


def _write_file(path: Path, content: bytes) -> None:
    """写入测试文件并创建父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _run_git(repository: Path, *arguments: str) -> str:
    """执行 Git 命令并返回标准输出。"""
    completed = subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _create_resource_repository(tmp_path: Path) -> tuple[Path, str, str]:
    """创建包含两个提交的本地 Android 资源仓库。"""
    repository = tmp_path / "resource-source"
    repository.mkdir()
    _run_git(repository, "init", "-b", "main")
    _run_git(repository, "config", "user.name", "Resource Test")
    _run_git(repository, "config", "user.email", "resource-test@example.invalid")
    _write_file(repository / ".gitignore", b"ignored.assetbundle\n")
    _write_file(repository / "config/item.txt", b"version-one")
    _write_file(repository / "ui/removed.assetbundle", b"old-bundle")
    _run_git(repository, "add", ".")
    _run_git(repository, "commit", "-m", "first")
    first_commit = _run_git(repository, "rev-parse", "HEAD")

    _write_file(repository / "config/item.txt", b"version-two")
    (repository / "ui/removed.assetbundle").unlink()
    _write_file(repository / "ui/added.assetbundle", b"new-bundle")
    _run_git(repository, "add", "-A")
    _run_git(repository, "commit", "-m", "second")
    second_commit = _run_git(repository, "rev-parse", "HEAD")
    return repository, first_commit, second_commit


def test_android_resource_sync_materializes_exact_commit_and_removes_stale_files(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Android 打包必须使用明确提交并让 StreamingAssets 只反映该提交内容。"""
    repository, first_commit, second_commit = _create_resource_repository(tmp_path)
    root = tmp_path / "template"
    work_root = tmp_path / "workspace"
    root.mkdir()
    work_root.mkdir()
    monkeypatch.setattr(
        ANDROID_SCRIPT,
        "load_platform",
        lambda platform: {"resource_repo": str(repository), "resource_dir": "BuildRes_android"},
    )
    monkeypatch.setattr(ANDROID_SCRIPT, "remote_url_for_host", lambda url: url)
    monkeypatch.setattr(ANDROID_SCRIPT, "github_git_config_args", lambda: [])

    ANDROID_SCRIPT._sync_resources(root, work_root, first_commit)
    streaming = root / ANDROID_SCRIPT.STREAMING_RELATIVE
    assert (streaming / "config/item.txt").read_bytes() == b"version-one"
    assert (streaming / "ui/removed.assetbundle").is_file()
    materialized = work_root / "BuildRes_android"
    _write_file(materialized / "ignored.assetbundle", b"must-not-enter-package")

    ANDROID_SCRIPT._sync_resources(root, work_root, second_commit)

    assert (streaming / "config/item.txt").read_bytes() == b"version-two"
    assert not (streaming / "ui/removed.assetbundle").exists()
    assert (streaming / "ui/added.assetbundle").read_bytes() == b"new-bundle"
    assert not (streaming / "ignored.assetbundle").exists()
    assert _run_git(materialized, "rev-parse", "HEAD") == second_commit


def test_android_resource_sync_rejects_symlink_before_replacing_package_resources(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """固定提交包含符号链接时必须在清空目标前失败。"""
    repository, first_commit, _ = _create_resource_repository(tmp_path)
    blob = subprocess.run(
        ["git", "-C", str(repository), "hash-object", "-w", "--stdin"],
        check=True,
        capture_output=True,
        input=b"../outside.assetbundle",
    ).stdout.decode("ascii").strip()
    _run_git(
        repository,
        "update-index",
        "--add",
        "--cacheinfo",
        f"120000,{blob},ui/link.assetbundle",
    )
    _run_git(repository, "commit", "-m", "symlink")
    symlink_commit = _run_git(repository, "rev-parse", "HEAD")
    root = tmp_path / "template"
    work_root = tmp_path / "workspace"
    root.mkdir()
    work_root.mkdir()
    monkeypatch.setattr(
        ANDROID_SCRIPT,
        "load_platform",
        lambda platform: {"resource_repo": str(repository), "resource_dir": "BuildRes_android"},
    )
    monkeypatch.setattr(ANDROID_SCRIPT, "remote_url_for_host", lambda url: url)
    monkeypatch.setattr(ANDROID_SCRIPT, "github_git_config_args", lambda: [])
    ANDROID_SCRIPT._sync_resources(root, work_root, first_commit)
    streaming = root / ANDROID_SCRIPT.STREAMING_RELATIVE

    error = None
    try:
        ANDROID_SCRIPT._sync_resources(root, work_root, symlink_commit)
    except ValueError as caught:
        error = caught

    assert error is not None
    assert "符号链接" in str(error)
    assert (streaming / "config/item.txt").read_bytes() == b"version-one"


def test_android_package_reads_resource_identity_from_parameters(monkeypatch: Any) -> None:
    """Android 打包必须从参数读取固定资源提交、版本和可配置入口。"""
    commit = "a" * 40
    entry_url = "http://192.168.5.62:8090/hotupdate/android/entry.json"
    monkeypatch.setenv("RESOURCE_COMMIT", commit)
    monkeypatch.setenv("RESOURCE_VERSION", "2")
    monkeypatch.setenv("HOTUPDATE_ENTRY_URL", entry_url)

    actual_commit, package_version, actual_entry_url = (
        ANDROID_SCRIPT._read_package_hotupdate_inputs()
    )

    assert actual_commit == commit
    assert package_version == 2
    assert actual_entry_url == entry_url


def test_android_package_rejects_missing_resource_commit(monkeypatch: Any) -> None:
    """未提供固定资源提交时不得静默使用资源仓库最新 main。"""
    monkeypatch.delenv("RESOURCE_COMMIT", raising=False)
    monkeypatch.setenv("RESOURCE_VERSION", "2")
    monkeypatch.setenv(
        "HOTUPDATE_ENTRY_URL",
        "http://192.168.5.62:8090/hotupdate/android/entry.json",
    )

    error = None
    try:
        ANDROID_SCRIPT._read_package_hotupdate_inputs()
    except RuntimeError as caught:
        error = caught

    assert error is not None
    assert "RESOURCE_COMMIT" in str(error)


def test_android_package_rejects_invalid_entry_url_before_modifying_resources(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """非法入口参数必须在任何资源目录清理前失败。"""
    monkeypatch.setenv("RESOURCE_COMMIT", "a" * 40)
    monkeypatch.setenv("RESOURCE_VERSION", "2")
    monkeypatch.setenv(
        "HOTUPDATE_ENTRY_URL",
        "http://192.168.5.62:8090/hotupdate/android/entry.json?token=secret",
    )

    error = None
    try:
        ANDROID_SCRIPT._read_package_hotupdate_inputs()
    except RuntimeError as caught:
        error = caught

    assert error is not None
    assert "HOTUPDATE_ENTRY_URL" in str(error)
    assert "secret" not in str(error)


def test_android_package_release_rejects_http_entry_url() -> None:
    """Release 包只允许 HTTPS，Debug 测试包允许内网 HTTP。"""
    http_url = "http://192.168.5.62:8090/hotupdate/android/entry.json"
    https_url = "https://example.invalid/hotupdate/android/entry.json"
    error = None
    try:
        ANDROID_SCRIPT._validate_entry_url_for_build(http_url, False)
    except RuntimeError as caught:
        error = caught

    assert error is not None
    assert "HTTPS" in str(error)
    ANDROID_SCRIPT._validate_entry_url_for_build(http_url, True)
    ANDROID_SCRIPT._validate_entry_url_for_build(https_url, False)


def test_android_package_filters_local_http_candidates_only_for_release() -> None:
    """Debug 保留本地优先顺序，Release 跳过 HTTP 本地候选并使用 COS 兜底。"""
    home = "http://192.168.199.180:8090/hotupdate/android/entry.json"
    company = "http://192.168.5.62:8090/hotupdate/android/entry.json"
    cos = "https://bucket.invalid/versions/android/entry.json"

    debug = ANDROID_SCRIPT._select_entry_urls_for_build(home, (company, cos), True)
    release = ANDROID_SCRIPT._select_entry_urls_for_build(home, (company, cos), False)

    assert debug == (home, company, cos)
    assert release == (cos,)


def test_android_package_writes_runtime_inputs_after_resource_sync(tmp_path: Path) -> None:
    """Android 包必须把入口配置和最终包内清单写入 StreamingAssets。"""
    root = tmp_path / "template"
    streaming = root / ANDROID_SCRIPT.STREAMING_RELATIVE
    _write_file(streaming / "ui/login.assetbundle", b"bundle-content")
    entry_url = "http://192.168.5.62:8090/hotupdate/android/entry.json"

    ANDROID_SCRIPT._write_hotupdate_runtime_inputs(root, 2, entry_url)

    config = json.loads((streaming / "hotupdate.json").read_text(encoding="utf-8"))
    assert config["entryUrl"] == entry_url
    assert config["packageVersion"] == 2
    manifest = (streaming / "internal_file_list.txt").read_bytes()
    assert b"ui/login.assetbundle" in manifest
    assert b"hotupdate.json" not in manifest


def test_ios_project_discovery_prefers_unity_phone_project(tmp_path: Path) -> None:
    """验证 Unity 导出目录同时存在多个工程时优先定位 Unity-iPhone.xcodeproj。"""
    (tmp_path / "Other.xcodeproj").mkdir()
    expected = tmp_path / "Unity-iPhone.xcodeproj"
    expected.mkdir()

    assert IOS_SCRIPT._find_xcodeproj(tmp_path) == expected


def test_ios_launch_screen_uses_white_background_only(tmp_path: Path) -> None:
    """验证系统启动屏只配置白色背景，不绘制启动图片。"""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    with (project_dir / "Info.plist").open("wb") as info_file:
        plistlib.dump(
            {
                "CFBundleIdentifier": "com.spacetime.template",
                "UILaunchStoryboardName": "LaunchScreen-iPhone",
                "UILaunchStoryboardName~ipad": "LaunchScreen-iPad",
            },
            info_file,
        )
    (project_dir / IOS_SCRIPT.IOS_LAUNCH_ASSET_CATALOG_RELATIVE).mkdir(parents=True)
    legacy_image_names = (
        "LaunchScreen-iPhonePortrait.png",
        "LaunchScreen-iPhoneLandscape.png",
        "LaunchScreen-iPad.png",
    )
    for image_name in legacy_image_names:
        (project_dir / image_name).write_bytes(b"unity-dark-launch-image")
    xcodeproj = project_dir / "Unity-iPhone.xcodeproj"
    xcodeproj.mkdir()
    pbxproj_path = xcodeproj / "project.pbxproj"
    pbxproj_path.write_text(
        """// !$*UTF8*$!
{
/* Begin PBXBuildFile section */
/* End PBXBuildFile section */

/* Begin PBXFileReference section */
/* End PBXFileReference section */

/* Begin PBXGroup section */
		29B97314FDCFA39411CA2CEA /* CustomTemplate */ = {
			isa = PBXGroup;
			children = (
				1E24B93E9D27D99850693BAF /* LaunchScreen-iPhoneLandscape.png */,
			);
		};
/* End PBXGroup section */

/* Begin PBXResourcesBuildPhase section */
		1D60588D0D05DD3D006BFB54 /* Resources */ = {
			isa = PBXResourcesBuildPhase;
			files = (
				415674EFD2EC187355BC05B1 /* LaunchScreen-iPhoneLandscape.png in Resources */,
			);
		};
/* End PBXResourcesBuildPhase section */
}
""",
        encoding="utf-8",
    )

    IOS_SCRIPT._apply_ios_launch_screen_background(project_dir, "20")

    with (project_dir / "Info.plist").open("rb") as info_file:
        info = plistlib.load(info_file)
    assert not any(key.startswith("UILaunchStoryboardName") for key in info)
    assert info["UILaunchScreen"] == {
        "UIColorName": "LaunchBackground",
        "UIImageName": "LaunchWhite",
    }
    assert info["CFBundleVersion"] == "20"

    colorset_path = (
        project_dir
        / IOS_SCRIPT.IOS_LAUNCH_ASSET_CATALOG_RELATIVE
        / "LaunchBackground.colorset"
        / "Contents.json"
    )
    colorset = json.loads(colorset_path.read_text(encoding="utf-8"))
    assert len(colorset["colors"]) == 2
    assert all(
        color["color"]["components"]
        == {"red": "1.000", "green": "1.000", "blue": "1.000", "alpha": "1.000"}
        for color in colorset["colors"]
    )
    expected_white_png = IOS_SCRIPT._build_solid_png_bytes(1, 1, (255, 255, 255, 255))
    assert expected_white_png.startswith(b"\x89PNG\r\n\x1a\n")
    for image_name in legacy_image_names:
        assert (project_dir / image_name).read_bytes() == expected_white_png
    loose_white_png = IOS_SCRIPT._build_solid_png_bytes(
        IOS_SCRIPT.IOS_LAUNCH_WHITE_IMAGE_SIZE,
        IOS_SCRIPT.IOS_LAUNCH_WHITE_IMAGE_SIZE,
        (255, 255, 255, 255),
    )
    assert (project_dir / "LaunchWhite.png").read_bytes() == loose_white_png
    pbxproj = pbxproj_path.read_text(encoding="utf-8")
    assert "LaunchWhite.png in Resources */ = {isa = PBXBuildFile" in pbxproj
    assert "lastKnownFileType = image.png; path = LaunchWhite.png" in pbxproj
    assert "/* LaunchWhite.png */," in pbxproj
    assert "/* LaunchWhite.png in Resources */," in pbxproj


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


def test_ios_xcode_exports_keep_latest_versions_and_project_archives(tmp_path: Path) -> None:
    """验证 Xcode 导出与其工程压缩包按同一时间戳限量保留，且不会误删其他文件。"""
    export_root = tmp_path / "out" / "ios"
    export_root.mkdir(parents=True)
    timestamps = [f"2026_12_19_0000{index:02d}" for index in range(12)]
    for timestamp in timestamps:
        (export_root / timestamp / "project").mkdir(parents=True)
    (export_root / "game_2026_12_19_000000_xcode.zip").write_bytes(b"old")

    current_timestamp = "2026_12_19_235959"
    (export_root / current_timestamp / "project").mkdir(parents=True)
    current_archive = export_root / f"game_{current_timestamp}_xcode.zip"
    current_archive.write_bytes(b"current")
    unrelated_dir = export_root / "keep-me"
    unrelated_dir.mkdir()
    unrelated_file = export_root / "keep-me.txt"
    unrelated_file.write_text("keep", encoding="utf-8")

    removed = IOS_SCRIPT._prune_xcode_exports(
        export_root,
        10,
        current_timestamp,
    )

    remaining_timestamps = sorted(
        item.name
        for item in export_root.iterdir()
        if IOS_SCRIPT.IOS_XCODE_EXPORT_DIR_PATTERN.fullmatch(item.name) is not None
    )
    assert len(remaining_timestamps) == 10
    assert current_timestamp in remaining_timestamps
    assert "2026_12_19_000000" not in remaining_timestamps
    assert "2026_12_19_000001" not in remaining_timestamps
    assert "2026_12_19_000002" not in remaining_timestamps
    assert not (export_root / "game_2026_12_19_000000_xcode.zip").exists()
    assert current_archive.exists()
    assert unrelated_dir.exists()
    assert unrelated_file.exists()
    assert len(removed) == 4


def test_ios_xcode_exports_default_to_keeping_only_the_current_build(tmp_path: Path) -> None:
    """验证未配置保留数量时，只保留当前构建的 Xcode 导出和工程压缩包。"""
    export_root = tmp_path / "out" / "ios"
    export_root.mkdir(parents=True)
    for timestamp in ("2026_12_18_120000", "2026_12_19_193750"):
        (export_root / timestamp / "project").mkdir(parents=True)
        (export_root / f"game_{timestamp}_xcode.zip").write_bytes(b"old")
    current_timestamp = "2026_12_20_180000"
    (export_root / current_timestamp / "project").mkdir(parents=True)
    current_archive = export_root / f"game_{current_timestamp}_xcode.zip"
    current_archive.write_bytes(b"current")

    removed = IOS_SCRIPT._prune_xcode_exports(
        export_root,
        int(IOS_SCRIPT.IOSPackageDefaults.XCODE_MAX_VERSIONS),
        current_timestamp,
    )

    remaining_timestamps = sorted(
        item.name
        for item in export_root.iterdir()
        if IOS_SCRIPT.IOS_XCODE_EXPORT_DIR_PATTERN.fullmatch(item.name) is not None
    )
    assert remaining_timestamps == [current_timestamp]
    assert current_archive.exists()
    assert len(removed) == 4


def test_ios_jenkins_artifact_staging_is_reset_for_each_build(tmp_path: Path) -> None:
    """验证每次构建先清空归档暂存目录，再只暂存本次生成的 IPA 或工程压缩包。"""
    staging_dir = tmp_path / "jenkins_artifacts" / "ios"
    staging_dir.mkdir(parents=True)
    (staging_dir / "game_previous_build.ipa").write_bytes(b"previous")

    IOS_SCRIPT._reset_artifact_staging(staging_dir)
    assert list(staging_dir.iterdir()) == []

    current_ipa = tmp_path / "out" / "game_current_build.ipa"
    current_ipa.parent.mkdir(parents=True)
    current_ipa.write_bytes(b"current-ipa")
    current_project = tmp_path / "out" / "game_current_build_xcode.zip"
    current_project.write_bytes(b"current-project")
    IOS_SCRIPT._stage_jenkins_artifact(staging_dir, current_ipa)
    IOS_SCRIPT._stage_jenkins_artifact(staging_dir, current_project)

    assert sorted(item.name for item in staging_dir.iterdir()) == [
        "game_current_build.ipa",
        "game_current_build_xcode.zip",
    ]
    assert (staging_dir / current_ipa.name).read_bytes() == b"current-ipa"


def test_ios_xcode_retention_limit_rejects_non_positive_or_invalid_values(
    monkeypatch: Any,
) -> None:
    """验证 Xcode 导出保留数量只接受正整数环境变量。"""
    monkeypatch.setenv("IOS_XCODE_MAX_VERSIONS", "0")
    invalid_zero = None
    try:
        IOS_SCRIPT._read_positive_int_env(
            "IOS_XCODE_MAX_VERSIONS",
            IOS_SCRIPT.IOSPackageDefaults.XCODE_MAX_VERSIONS,
        )
    except RuntimeError as error:
        invalid_zero = error
    assert invalid_zero is not None

    monkeypatch.setenv("IOS_XCODE_MAX_VERSIONS", "invalid")
    invalid_text = None
    try:
        IOS_SCRIPT._read_positive_int_env(
            "IOS_XCODE_MAX_VERSIONS",
            IOS_SCRIPT.IOSPackageDefaults.XCODE_MAX_VERSIONS,
        )
    except RuntimeError as error:
        invalid_text = error
    assert invalid_text is not None


def test_ios_package_reads_fixed_resource_identity_from_parameters(
    monkeypatch: Any,
) -> None:
    """iOS 打包必须从参数读取固定资源提交、版本和可配置入口。"""
    commit = "b" * 40
    entry_url = "http://192.168.199.180:8090/hotupdate/ios/entry.json"
    monkeypatch.setenv("RESOURCE_COMMIT", commit)
    monkeypatch.setenv("RESOURCE_VERSION", "6")
    monkeypatch.setenv("HOTUPDATE_ENTRY_URL", entry_url)

    actual_commit, actual_version, actual_entry_url = (
        IOS_SCRIPT._read_package_hotupdate_inputs(True, False)
    )

    assert actual_commit == commit
    assert actual_version == 6
    assert actual_entry_url == entry_url


def test_ios_empty_baseline_is_forbidden_for_release(monkeypatch: Any) -> None:
    """Release 包不得启用空逻辑基线测试。"""
    monkeypatch.setenv("RESOURCE_COMMIT", "b" * 40)
    monkeypatch.setenv("RESOURCE_VERSION", "6")
    monkeypatch.setenv(
        "HOTUPDATE_ENTRY_URL", "https://patch.example.invalid/hotupdate/ios/entry.json"
    )

    error = None
    try:
        IOS_SCRIPT._read_package_hotupdate_inputs(False, True)
    except RuntimeError as caught:
        error = caught

    assert error is not None
    assert "只允许 Debug" in str(error)


def test_ios_package_filters_local_http_candidates_only_for_release() -> None:
    """iOS Debug 保留本地到 COS 的顺序，Release 只保留 HTTPS 的 COS。"""
    home = "http://192.168.199.180:8090/hotupdate/ios/entry.json"
    company = "http://192.168.5.62:8090/hotupdate/ios/entry.json"
    cos = "https://bucket.invalid/versions/ios/entry.json"

    debug = IOS_SCRIPT._select_entry_urls_for_build(home, (company, cos), True)
    release = IOS_SCRIPT._select_entry_urls_for_build(home, (company, cos), False)

    assert debug == (home, company, cos)
    assert release == (cos,)


def test_ios_resource_sync_materializes_exact_commit(tmp_path: Path, monkeypatch: Any) -> None:
    """iOS 固定提交导出不得使用资源仓库工作副本中的残留文件。"""
    repository, first_commit, second_commit = _create_resource_repository(tmp_path)
    root = tmp_path / "template"
    work_root = tmp_path / "workspace"
    root.mkdir()
    work_root.mkdir()
    monkeypatch.setattr(
        IOS_SCRIPT,
        "load_platform",
        lambda platform: {"resource_repo": str(repository), "resource_dir": "BuildRes_ios"},
    )
    monkeypatch.setattr(IOS_SCRIPT, "remote_url_for_host", lambda url: url)
    monkeypatch.setattr(IOS_SCRIPT, "github_git_config_args", lambda: [])

    IOS_SCRIPT._sync_resources(root, work_root, first_commit)
    streaming = root / IOS_SCRIPT.STREAMING_RELATIVE
    assert (streaming / "config/item.txt").read_bytes() == b"version-one"
    assert (streaming / "ui/removed.assetbundle").is_file()
    materialized = work_root / "BuildRes_ios"
    _write_file(materialized / "ignored.assetbundle", b"must-not-enter-package")

    IOS_SCRIPT._sync_resources(root, work_root, second_commit)

    assert (streaming / "config/item.txt").read_bytes() == b"version-two"
    assert not (streaming / "ui/removed.assetbundle").exists()
    assert (streaming / "ui/added.assetbundle").read_bytes() == b"new-bundle"
    assert not (streaming / "ignored.assetbundle").exists()
    assert _run_git(materialized, "rev-parse", "HEAD") == second_commit


def test_ios_empty_baseline_keeps_resources_but_writes_empty_manifest(tmp_path: Path) -> None:
    """空逻辑基线测试保留 IPA 物理资源，同时生成零版本和零行清单。"""
    root = tmp_path / "template"
    streaming = root / IOS_SCRIPT.STREAMING_RELATIVE
    _write_file(streaming / "ui/login.assetbundle", b"bundle-content")
    entry_url = "http://192.168.199.180:8090/hotupdate/ios/entry.json"

    IOS_SCRIPT._write_hotupdate_runtime_inputs(root, 6, entry_url, True)

    config = json.loads((streaming / "hotupdate.json").read_text(encoding="utf-8"))
    assert config["packageVersion"] == 0
    assert config["allowEmptyBaselineForDebug"] is True
    assert config["entryUrl"] == entry_url
    assert (streaming / "internal_file_list.txt").read_bytes() == b""
    assert (streaming / "ui/login.assetbundle").read_bytes() == b"bundle-content"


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
