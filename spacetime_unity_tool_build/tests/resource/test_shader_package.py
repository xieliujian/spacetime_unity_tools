"""Shader 打包命令与尺寸解析的回归测试。"""

import subprocess
import sys
from pathlib import Path

import pytest

from resource.shader_package import (
    NON_SHADER_DATABASE_PATHS,
    SHADER_COMMIT_PATHS,
    build_unity_command,
    clear_shader_cache,
    default_unity_exe,
    parse_bundle_sizes,
    restore_non_shader_databases,
    resolve_shader_container_output_root,
    resolve_platform,
)


def test_resolve_platform_maps_windows_to_standalone() -> None:
    """验证平台名映射。"""
    assert resolve_platform("windows") == "standalone"
    assert resolve_platform("android") == "android"
    assert resolve_platform("ios") == "ios"
    assert resolve_platform("webgl") == "webgl"

    with pytest.raises(ValueError):
        resolve_platform("ps5")


def test_default_unity_exe_uses_macos_editor_on_darwin(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 macOS 节点自动选择 Unity.app 批处理入口，Windows 保持原默认路径。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    assert default_unity_exe().endswith("Unity.app/Contents/MacOS/Unity")
    monkeypatch.setattr(sys, "platform", "win32")
    assert default_unity_exe().endswith("Unity.exe")


def test_build_unity_command_contains_shader_arguments(tmp_path: Path) -> None:
    """验证 Unity 命令包含 shader 开关、日志文件、平台与输出目录。"""
    unity = tmp_path / "Unity.exe"
    unity.write_text("", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    output = tmp_path / "BuildRes"
    output.mkdir()
    log_file = tmp_path / "log" / "00001_other_shader.log"

    command = build_unity_command(unity, project, output, "android", log_file)

    assert "-batchmode" in command
    assert "ST.Core.Builder.Build" in command
    assert "-logFile" in command
    assert str(log_file) in command
    assert "-BUILD_SHADER" in command
    assert "BUILD_TARGET_NAME=android" in command
    assert "RES_OUT_PUT_DIR_PATH=" + str(output) in command
    assert "SHADER_CONTAINER_OUTPUT_ROOT=Assets/Shaders" in command


def test_resolve_shader_container_output_root_requires_assets_path() -> None:
    """验证容器输出根目录规范化到 project 的 Assets 目录。"""
    normalized = resolve_shader_container_output_root("Assets\\Shaders\\")

    assert normalized == "Assets/Shaders"

    with pytest.raises(ValueError):
        resolve_shader_container_output_root("Packages/com.spacetime.core/Shaders")

    with pytest.raises(ValueError):
        resolve_shader_container_output_root("Assets/../Shaders")


def test_clear_shader_cache_removes_library_cache(tmp_path: Path) -> None:
    """验证打包前清理 Shader 缓存目录。"""
    project = tmp_path / "project"
    cache_dir = project / "Library" / "ShaderCache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "variants.bin").write_text("cached", encoding="utf-8")

    removed = clear_shader_cache(project)

    assert removed == ["Library/ShaderCache"]
    assert not cache_dir.exists()


def test_parse_bundle_sizes_reads_compiled_size(tmp_path: Path) -> None:
    """验证解析 Unity 的编译尺寸与分类占用，忽略源文件清单。"""
    log_file = tmp_path / "shader.log"
    log_file.write_text(
        "-------------------------------------------------------------------------------\n"
        "Bundle Name: shader_scene.assetbundle\n"
        "Compressed Size:1.2 mb\n"
        "Uncompressed usage by category (Percentages based on user generated assets only):\n"
        "Shaders                2.1 mb\t 95.0% \n"
        "File headers           93.3 kb\t  4.2% \n"
        "Total User Assets      2.2 mb\t100.0% \n"
        "Complete build size    2.2 mb\n"
        "Used Assets and files from the Resources folder, sorted by uncompressed size:\n"
        " 1011.2 kb\t 45.0% Assets/LingRen/Shader/Scene/SceneObjBaseLit.shader\n"
        "-------------------------------------------------------------------------------\n",
        encoding="utf-8",
    )

    reports = parse_bundle_sizes(log_file)

    assert len(reports) == 1
    assert reports[0].name == "shader_scene.assetbundle"
    assert reports[0].compressed_kb == pytest.approx(1228.8)
    assert reports[0].uncompressed_kb == pytest.approx(2252.8)
    shaders = [item for item in reports[0].categories if item[0] == "Shaders"][0]
    assert shaders[1] == pytest.approx(2150.4)
    assert shaders[2] == pytest.approx(95.0)


def test_shader_commit_only_owns_depend_and_build_list() -> None:
    """验证 Shader 任务不会提交由 UI 等业务任务维护的数据库。"""
    assert SHADER_COMMIT_PATHS == ("depend", "builds.txt")


def test_restore_non_shader_databases_preserves_existing_records(tmp_path: Path) -> None:
    """验证 Shader 构建后恢复含 UI 记录的数据库，并清理新生成的数据库文件。"""
    repo = tmp_path / "BuildRes"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "测试"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    ui_database = repo / "assetbundledb_ui.txt"
    ui_database.write_text(
        "depend/shader_ui.assetbundle\t3\nui/prefab/loginformalpanel\t4\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["git", "add", "assetbundledb_ui.txt"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "初始化资源库"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    expected_ui_database = ui_database.read_bytes()
    for relative_path in NON_SHADER_DATABASE_PATHS:
        (repo / relative_path).write_text("depend/shader_ui.assetbundle\t3\n", encoding="utf-8")

    restore_non_shader_databases(repo)

    assert ui_database.read_bytes() == expected_ui_database
    for relative_path in NON_SHADER_DATABASE_PATHS:
        if relative_path != "assetbundledb_ui.txt":
            assert not (repo / relative_path).exists()
