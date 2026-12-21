"""UI 打包命令构造的回归测试。"""

from pathlib import Path
import platform
import sys

import pytest

from resource.ui_package import (
    build_unity_command,
    pack_atlases,
    patch_tpsheet,
    resolve_texture_packer,
    restore_atlas_source_data,
    snapshot_atlas_source_data,
)


def test_build_unity_command_contains_ui_arguments(tmp_path: Path) -> None:
    """验证 UI 打包命令包含类别开关、平台、输出目录与日志文件。"""
    unity = tmp_path / "Unity.exe"
    unity.write_text("", encoding="utf-8")
    project = tmp_path / "art_ui"
    project.mkdir()
    output = tmp_path / "BuildRes"
    output.mkdir()
    log_file = tmp_path / "log" / "00001_other_ui.log"

    command = build_unity_command(unity, project, output, "windows", log_file)

    assert "-batchmode" in command
    assert "ST.Core.Builder.Build" in command
    assert "-BUILD_UI" in command
    assert "-logFile" in command
    assert str(log_file) in command
    assert "BUILD_TARGET_NAME=standalone" in command
    assert "RES_OUT_PUT_DIR_PATH=" + str(output) in command


def test_resolve_texture_packer_selects_macos_arm_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 macOS arm64 节点使用工具仓库里对应的 TexturePacker 可执行文件。"""
    monkeypatch.delenv("TEXTURE_PACKER_EXE", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    result = resolve_texture_packer()
    assert result is not None
    assert result.is_file()
    assert result.parent.name == "macosarm"


def test_pack_atlases_uses_max_size_compatible_with_macos_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证图集命令使用兼容版的 --max-size，且不再传 --max-width/--max-height。"""
    project = tmp_path / "art_ui"
    source = project / "Assets" / "UI" / "AtlasResources" / "BagPanel"
    source.mkdir(parents=True)
    (source / "bg.png").write_bytes(b"png")
    fake_packer = tmp_path / "TexturePacker"
    fake_packer.write_text("", encoding="utf-8")
    captured: list[str] = []

    def fake_run(command: list[str], check: bool) -> None:
        captured.extend(command)
        sheet = Path(command[command.index("--sheet") + 1])
        data = Path(command[command.index("--data") + 1])
        sheet.write_bytes(b"")
        data.write_text("bg;1;4;12;12;0.5;0.5\n", encoding="utf-8")

    monkeypatch.setattr("resource.ui_package.subprocess.run", fake_run)
    assert pack_atlases(project, fake_packer) == 1
    assert "--max-size" in captured
    assert captured[captured.index("--max-size") + 1] == "1024"
    assert "--max-width" not in captured
    assert "--max-height" not in captured


def test_pack_atlases_discovers_login_panel_and_skips_internal_backgrounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证登录控件走正常面板图集目录，内部登录背景不会被整目录打包。"""
    project = tmp_path / "art_ui"
    sources = {
        project
        / "Assets"
        / "UI"
        / "AtlasResources"
        / "BagPanel"
        / "panel.png": "bag",
        project
        / "Assets"
        / "UI"
        / "AtlasResources"
        / "LoginPanel"
        / "logo.png": "login",
        project
        / "Assets"
        / "UI"
        / "Texture"
        / "bg"
        / "login"
        / "LoginBackground.jpg": "background",
    }
    for path in sources:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"image")
    fake_packer = tmp_path / "TexturePacker"
    fake_packer.write_text("", encoding="utf-8")
    commands: list[list[str]] = []

    def fake_run(command: list[str], check: bool) -> None:
        commands.append(command)
        sheet = Path(command[command.index("--sheet") + 1])
        data = Path(command[command.index("--data") + 1])
        sheet.write_bytes(b"")
        data.write_text(f"{sheet.stem};1;4;8;8;0.5;0.5\n", encoding="utf-8")

    monkeypatch.setattr("resource.ui_package.subprocess.run", fake_run)

    assert pack_atlases(project, fake_packer) == 2
    sheets = {
        Path(command[command.index("--sheet") + 1]).name for command in commands
    }
    assert sheets == {"BagPanel.png", "LoginPanel.png"}
    assert all("Texture/bg/login" not in str(command) for command in commands)


def test_patch_tpsheet_writes_pivot_and_border(tmp_path: Path) -> None:
    """验证 tpsheet 补丁写入源贴图的 pivot 与九宫格边框。"""
    source_dir = tmp_path / "GMBoxPanel"
    source_dir.mkdir()
    (source_dir / "bg_4px_alpha.png").write_bytes(b"")
    meta = source_dir / "bg_4px_alpha.png.meta"
    meta.write_text(
        "TextureImporter:\n"
        "  spritePivot: {x: 0.25, y: 0.75}\n"
        "  spriteBorder: {x: 6, y: 5, z: 4, w: 3}\n",
        encoding="utf-8",
    )
    data = tmp_path / "GMBoxPanel.tpsheet"
    data.write_text(
        "#\n"
        "# Sprite sheet: GMBoxPanel.png (308 x 124)\n"
        "#\n"
        "\n"
        "bg_4px_alpha;1;4;12;12;0.5;0.5\n",
        encoding="utf-8",
    )

    patch_tpsheet(data, source_dir)

    lines = data.read_text(encoding="utf-8").splitlines()
    assert ":format=40300" in lines
    assert ":pivotpoints=enabled" in lines
    assert ":borders=enabled" in lines
    assert "bg_4px_alpha;1;4;12;12;0.25;0.75;6;4;3;5" in lines


def test_patch_tpsheet_is_idempotent(tmp_path: Path) -> None:
    """重复补丁不重复追加格式头与边框列。"""
    source_dir = tmp_path / "GMBoxPanel"
    source_dir.mkdir()
    (source_dir / "bg2x2.png").write_bytes(b"")
    meta = source_dir / "bg2x2.png.meta"
    meta.write_text(
        "TextureImporter:\n"
        "  spriteBorder: {x: 0, y: 0, z: 0, w: 0}\n",
        encoding="utf-8",
    )
    data = tmp_path / "GMBoxPanel.tpsheet"
    data.write_text("bg2x2;1;17;16;16;0.5;0.5\n", encoding="utf-8")

    patch_tpsheet(data, source_dir)
    first_text = data.read_text(encoding="utf-8")
    patch_tpsheet(data, source_dir)
    second_text = data.read_text(encoding="utf-8")

    assert first_text == second_text
    assert first_text.count(":format=40300") == 1
    assert first_text.count(":pivotpoints=enabled") == 1
    assert first_text.count(":borders=enabled") == 1
    assert "bg2x2;1;17;16;16;0.5;0.5;0;0;0;0" in first_text


def test_restore_atlas_source_data_recovers_existing_files_and_removes_new_files(
    tmp_path: Path,
) -> None:
    """验证构建后能够还原源清单，并清理构建期间新增的清单与 meta。"""
    project = tmp_path / "art_ui"
    source_dir = project / "Assets" / "UI" / "AtlasResources" / "BagPanel"
    source_dir.mkdir(parents=True)
    asset = source_dir / "BagPanelSpritesData.asset"
    asset_meta = source_dir / "BagPanelSpritesData.asset.meta"
    asset.write_text("source-data", encoding="utf-8")
    asset_meta.write_text("source-meta", encoding="utf-8")

    snapshot = snapshot_atlas_source_data(project)

    asset.write_text("atlas-data", encoding="utf-8")
    asset_meta.unlink()
    generated_dir = project / "Assets" / "UI" / "AtlasResources" / "NewPanel"
    generated_dir.mkdir()
    generated_asset = generated_dir / "NewPanelSpritesData.asset"
    generated_meta = generated_dir / "NewPanelSpritesData.asset.meta"
    generated_asset.write_text("generated-data", encoding="utf-8")
    generated_meta.write_text("generated-meta", encoding="utf-8")

    restore_atlas_source_data(project, snapshot)

    assert asset.read_text(encoding="utf-8") == "source-data"
    assert asset_meta.read_text(encoding="utf-8") == "source-meta"
    assert not generated_asset.exists()
    assert not generated_meta.exists()


def test_snapshot_atlas_source_data_returns_empty_when_root_is_missing(
    tmp_path: Path,
) -> None:
    """验证缺少 AtlasResources 目录时快照返回空映射。"""
    assert snapshot_atlas_source_data(tmp_path) == {}
