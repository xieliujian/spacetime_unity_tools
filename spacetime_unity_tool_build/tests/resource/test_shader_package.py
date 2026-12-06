"""Shader 打包命令构造的回归测试。"""

from pathlib import Path

import pytest

from resource.shader_package import (
    build_unity_command,
    clear_shader_cache,
    parse_bundle_reports,
    resolve_platform,
)


def test_resolve_platform_maps_windows_to_standalone() -> None:
    """验证平台名映射。"""
    assert resolve_platform("windows") == "standalone"
    assert resolve_platform("android") == "android"
    assert resolve_platform("ios") == "ios"

    with pytest.raises(ValueError):
        resolve_platform("ps5")


def test_build_unity_command_contains_shader_arguments(tmp_path: Path) -> None:
    """验证 Unity 命令包含 shader 开关、平台与输出目录。"""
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


def test_parse_bundle_reports_reads_unity_bundle_block(tmp_path: Path) -> None:
    """验证解析 Unity 的 bundle 报告块与占用资源列表。"""
    log_file = tmp_path / "shader.log"
    log_file.write_text(
        "-------------------------------------------------------------------------------\n"
        "Bundle Name: shader_scene.assetbundle\n"
        "Compressed Size:26.7 kb\n"
        "Uncompressed usage by category (Percentages based on user generated assets only):\n"
        "Shaders                31.4 kb\t 28.8% \n"
        "Complete build size    109.0 kb\n"
        "Used Assets and files from the Resources folder, sorted by uncompressed size:\n"
        " 24.8 kb\t 22.7% Packages/com.spacetime.core/Shaders/Scene/SceneObjLit.shader\n"
        "  0.2 kb\t  0.2% AssetBundle Object\n"
        "-------------------------------------------------------------------------------\n",
        encoding="utf-8",
    )

    reports = parse_bundle_reports(log_file)

    assert len(reports) == 1
    assert reports[0].name == "shader_scene.assetbundle"
    assert reports[0].compressed_kb == pytest.approx(26.7)
    assert reports[0].uncompressed_kb == pytest.approx(109.0)
    assert [(category.name, category.size_kb) for category in reports[0].categories] == [("Shaders", pytest.approx(31.4))]
    assert [asset.path for asset in reports[0].assets] == [
        "Packages/com.spacetime.core/Shaders/Scene/SceneObjLit.shader",
        "AssetBundle Object",
    ]
    assert reports[0].assets[0].percent == pytest.approx(22.7)



def test_clear_shader_cache_removes_library_cache(tmp_path: Path) -> None:
    """验证打包前清理 Shader 缓存目录。"""
    project = tmp_path / "project"
    cache_dir = project / "Library" / "ShaderCache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "variants.bin").write_text("cached", encoding="utf-8")

    removed = clear_shader_cache(project)

    assert removed == ["Library/ShaderCache"]
    assert not cache_dir.exists()
