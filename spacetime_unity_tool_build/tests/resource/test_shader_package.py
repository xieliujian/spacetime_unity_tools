"""Shader 打包命令构造的回归测试。"""

from pathlib import Path

import pytest

from resource.shader_package import (
    build_unity_command,
    parse_bundle_reports,
    parse_shader_sizes,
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


def test_parse_shader_sizes_reads_unity_statistics(tmp_path: Path) -> None:
    """验证从 Unity 日志解析每个 shader 的压缩与未压缩体积。"""
    log_file = tmp_path / "shader.log"
    log_file.write_text(
        "Serialized binary data for shader SpaceTime/Scene/SceneObjLit in 0.00s\n"
        "***Player size statistics***\n"
        "Total compressed size 26.7 KB. Total uncompressed size 109.0 KB.\n"
        "Serialized binary data for shader SpaceTime/UI/Default in 0.00s\n"
        "Total compressed size 1.6 KB. Total uncompressed size 4.2 KB.\n",
        encoding="utf-8",
    )

    sizes = parse_shader_sizes(log_file)

    assert [size.name for size in sizes] == ["SpaceTime/Scene/SceneObjLit", "SpaceTime/UI/Default"]
    assert sizes[0].compressed_kb == pytest.approx(26.7)
    assert sizes[0].uncompressed_kb == pytest.approx(109.0)
    assert sizes[1].uncompressed_kb == pytest.approx(4.2)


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
    assert [asset.path for asset in reports[0].assets] == [
        "Packages/com.spacetime.core/Shaders/Scene/SceneObjLit.shader",
        "AssetBundle Object",
    ]
    assert reports[0].assets[0].percent == pytest.approx(22.7)

