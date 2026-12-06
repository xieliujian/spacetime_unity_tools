"""Shader 打包命令构造的回归测试。"""

from pathlib import Path

import pytest

from resource.shader_package import build_unity_command, clear_shader_cache, resolve_platform


def test_resolve_platform_maps_windows_to_standalone() -> None:
    """验证平台名映射。"""
    assert resolve_platform("windows") == "standalone"
    assert resolve_platform("android") == "android"
    assert resolve_platform("ios") == "ios"

    with pytest.raises(ValueError):
        resolve_platform("ps5")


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


def test_clear_shader_cache_removes_library_cache(tmp_path: Path) -> None:
    """验证打包前清理 Shader 缓存目录。"""
    project = tmp_path / "project"
    cache_dir = project / "Library" / "ShaderCache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "variants.bin").write_text("cached", encoding="utf-8")

    removed = clear_shader_cache(project)

    assert removed == ["Library/ShaderCache"]
    assert not cache_dir.exists()
