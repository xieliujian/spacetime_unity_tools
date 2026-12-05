"""Shader 打包命令构造的回归测试。"""

from pathlib import Path

import pytest

from resource.shader_package import build_unity_command, resolve_platform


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

    command = build_unity_command(unity, project, output, "android")

    assert "-batchmode" in command
    assert "ST.Core.Builder.Build" in command
    assert "-BUILD_SHADER" in command
    assert "BUILD_TARGET_NAME=android" in command
    assert "RES_OUT_PUT_DIR_PATH=" + str(output) in command

