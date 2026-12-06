"""Shader 打包命令构造的回归测试。"""

from pathlib import Path

import pytest

from resource.shader_package import build_unity_command, parse_shader_sizes, resolve_platform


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

