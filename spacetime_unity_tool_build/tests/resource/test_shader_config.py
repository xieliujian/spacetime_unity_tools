"""Shader 分组配置的回归测试。"""

from pathlib import Path

import pytest

from resource.shader_config import ShaderBundleGroup, ShaderPackageConfig


def _package(tmp_path: Path) -> Path:
    """创建带四个 Shader 目录的假包。"""
    package = tmp_path / "com.spacetime.core"
    for name in ("Character", "Scene", "UI"):
        (package / "Shaders" / name).mkdir(parents=True)
    (package / "Shaders" / "Character" / "CharLit.shader").write_text(
        "x", encoding="utf-8"
    )
    (package / "Shaders" / "Scene" / "SceneObjLit.shader").write_text(
        "x", encoding="utf-8"
    )
    (package / "Shaders" / "Scene" / "Ignore.txt").write_text("x", encoding="utf-8")
    (package / "Shaders" / "UI" / "UIDefault.shadergraph").write_text(
        "x", encoding="utf-8"
    )
    return package


def test_core_config_has_four_groups(tmp_path: Path) -> None:
    """验证 core 默认配置的分组名与 Bundle 名。"""
    package = _package(tmp_path)
    config = ShaderPackageConfig.for_core(package)

    assert [group.name for group in config.groups] == [
        "character",
        "particle",
        "scene",
        "ui",
    ]
    assert [group.bundle_name for group in config.groups] == [
        "depend/shader_character",
        "depend/shader_particle",
        "depend/shader_scene",
        "depend/shader_ui",
    ]
    assert config.missing_groups() == ("particle",)


def test_collect_group_files_filters_extensions(tmp_path: Path) -> None:
    """验证按分组收集资产并过滤非 Shader 后缀。"""
    package = _package(tmp_path)
    config = ShaderPackageConfig.for_core(package)

    scene = config.find_group("scene")
    assert scene is not None
    assert [path.name for path in config.collect_group_files(scene)] == [
        "SceneObjLit.shader"
    ]

    ui = config.find_group("ui")
    assert ui is not None
    assert [path.name for path in config.collect_group_files(ui)] == [
        "UIDefault.shadergraph"
    ]


def test_rejects_invalid_bundle_name() -> None:
    """验证 Bundle 必须使用 depend/shader_ 前缀。"""
    with pytest.raises(ValueError):
        ShaderBundleGroup("bad", "Bad", "shader_bad")


def test_rejects_duplicate_groups(tmp_path: Path) -> None:
    """验证重复分组名会被拒绝。"""
    package = _package(tmp_path)
    groups = (
        ShaderBundleGroup("a", "Scene", "depend/shader_a"),
        ShaderBundleGroup("a", "UI", "depend/shader_b"),
    )
    with pytest.raises(ValueError):
        ShaderPackageConfig(package, "Shaders", groups)

